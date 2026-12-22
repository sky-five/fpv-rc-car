import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from rccar import controls, protocol, settings  # noqa: E402
from rccar.setup_wizard import Wizard  # noqa: E402
from tests.fake_wheel import make, set_axis  # noqa: E402

UP, DOWN = 4, 5
STEER, COMBINED, GAS, BRAKE = 0, 1, 2, 5      # like a real ClubSport V2.5 in Windows


class Rig:
    """A fake Fanatec: second same-named controller, combined-pedals axis, load-cell brake."""

    def __init__(self, combined=True, separate=True, usb_pedals=False):
        self.t = 100.0
        self.base = make()
        self.twin = make(key="base|0|20|0", axes=0, buttons=20, hats=0)
        self.devs = {d.key: d for d in (self.base, self.twin)}
        self.pedals = self.base
        if usb_pedals:
            self.pedals = make(key="ped|6|0|0", name="FANATEC CSL Elite Pedals LC", axes=6, buttons=0, hats=0)
            self.devs[self.pedals.key] = self.pedals
        self.combined, self.separate = combined, separate
        self.wiz = Wizard(clock=lambda: self.t)
        self.mapper = None
        self.gas = self.brake = 0.0

    def tick(self, seconds=0.02):
        n = max(1, round(seconds / 0.02))
        for _ in range(n):
            self.t += 0.02
            self.wiz.feed(self.devs)
            if self.mapper:
                self.out = self.mapper.read(self.devs)

    def pedal(self, gas=None, brake=None, seconds=0.3):
        g0, b0 = self.gas, self.brake
        self.gas = self.gas if gas is None else gas
        self.brake = self.brake if brake is None else brake
        for i in range(1, 16):
            g = g0 + (self.gas - g0) * i / 15
            b = b0 + (self.brake - b0) * i / 15
            if self.separate:
                if gas is not None:
                    set_axis(self.pedals, GAS, 1 - 2 * g)
                if brake is not None:
                    set_axis(self.pedals, BRAKE, 1 - 2 * b)
            if self.combined:
                set_axis(self.pedals, COMBINED, b - g)
            self.tick(seconds / 15)

    def press(self, btn):
        self.base.buttons[btn] = True
        self.tick(0.1)
        self.base.buttons[btn] = False
        self.tick(0.1)

    def hat(self, x, y):
        self.base.hats[0] = (x, y)
        self.tick(0.1)
        self.base.hats[0] = (0, 0)
        self.tick(0.1)

    def turn(self, v):
        for i in range(10):
            set_axis(self.base, STEER, self.base.axes[STEER] + (v - self.base.axes[STEER]) * (i + 1) / 10)
            self.tick(0.03)

    def setup(self, until=None, trims=True):
        w = self.wiz
        w.command("start")
        self.tick()
        script = [
            ("up", lambda: self.press(UP)), ("down", lambda: self.press(DOWN)),
            ("left", lambda: (self.turn(-0.2), self.press(UP))),
            ("right", lambda: (self.turn(0.22), self.press(DOWN))),
            ("center", lambda: (self.turn(0.01), self.press(UP))),
            ("gas", lambda: (self.pedal(gas=1), self.tick(1.0), self.pedal(gas=0), self.tick(0.6))),
            ("brake", lambda: (self.pedal(brake=0.6), self.pedal(brake=0), self.tick(0.6))),
            ("handbrake", lambda: self.press(UP)),
            ("trim_left", lambda: self.hat(-1, 0) if trims else self.press(UP)),
            ("trim_right", lambda: self.hat(1, 0)), ("trim_reset", lambda: self.hat(0, -1)),
        ]
        for name, act in script:
            if name == until:
                return w
            if w.step == "test":
                break
            assert w.step == name, f"expected {name}, at {w.step} ({w.error})"
            act()
        assert w.step == "test", f"stuck at {w.step}: {w.error}"
        return w

    def drive(self):
        w = self.setup()
        self.pedal(gas=1); self.pedal(gas=0)
        self.pedal(brake=0.6); self.pedal(brake=0); self.tick(0.1)
        assert w.can_save()
        w.command("save")
        self.mapper = controls.Mapper(w.result, clock=lambda: self.t)
        self.tick()
        return w.result


class WizardTests(unittest.TestCase):
    def test_learns_fanatec_and_avoids_combined_axis(self):
        p = Rig().drive()
        self.assertEqual((p["gas"]["axis"], p["brake"]["axis"], p["steer"]["axis"]), (GAS, BRAKE, STEER))
        self.assertEqual((p["shift"]["up"]["btn"], p["shift"]["down"]["btn"]), (UP, DOWN))
        self.assertEqual(p["trim"]["right"], {"dev": "base|7|19|1", "hat": 0, "dir": [1, 0]})
        self.assertIsNone(p["handbrake"])

    def test_combined_only_pedals_are_refused(self):
        r = Rig(separate=False)
        w = r.setup(until="brake")
        r.pedal(brake=1); r.pedal(brake=0); r.tick(3)
        self.assertEqual(w.step, "brake")
        self.assertIn("shared", w.error)

    def test_usb_pedals_on_their_own_device(self):
        p = Rig(usb_pedals=True).drive()
        self.assertEqual(p["gas"]["dev"], "ped|6|0|0")
        self.assertEqual(p["steer"]["dev"], "base|7|19|1")

    def test_gas_held_down_is_not_mistaken_for_released(self):
        r = Rig()
        w = r.setup(until="gas")
        r.pedal(gas=1); r.tick(5)
        self.assertEqual(w.step, "gas")
        r.pedal(gas=0); r.tick(0.6)
        self.assertEqual(w.step, "brake")
        self.assertAlmostEqual(w.bound["gas"]["rest"], 1.0, 2)

    def test_pressing_gas_again_at_brake_step_recovers(self):
        r = Rig()
        w = r.setup(until="brake")
        r.pedal(gas=1); r.pedal(gas=0); r.tick(2)
        self.assertEqual(w.step, "brake")
        for _ in range(2):
            if w.step == "brake":
                r.pedal(brake=0.7); r.pedal(brake=0); r.tick(0.6)
        self.assertEqual(w.step, "handbrake")
        self.assertEqual((w.bound["gas"]["axis"], w.bound["brake"]["axis"]), (GAS, BRAKE))

    def test_mistakes_give_errors_not_progress(self):
        r = Rig()
        w = r.wiz
        w.command("start"); r.tick()
        r.press(UP); r.press(UP)
        self.assertEqual(w.step, "down"); self.assertIn("same paddle", w.error)
        r.press(DOWN); r.press(UP)
        self.assertEqual(w.step, "left"); self.assertTrue(w.error)
        r.turn(-0.2); r.press(UP); r.press(UP)
        self.assertEqual(w.step, "right"); self.assertTrue(w.error)
        r.turn(0.2); r.press(UP); r.press(UP)
        self.assertEqual(w.step, "center"); self.assertTrue(w.error)

    def test_cannot_save_before_trying_pedals(self):
        r = Rig(); w = r.setup(trims=False)
        self.assertFalse(w.can_save())
        w.command("save"); self.assertIsNone(w.result)
        r.pedal(gas=1); r.pedal(brake=0.7)
        self.assertFalse(w.can_save())                 # still pressed
        r.pedal(gas=0); r.pedal(brake=0); r.tick(0.1)
        self.assertTrue(w.can_save())

    def test_back_and_cancel(self):
        r = Rig(); w = r.setup(until="gas")
        w.command("back"); self.assertEqual(w.step, "center")
        w.command("cancel"); self.assertFalse(w.state()["active"])


class DrivingTests(unittest.TestCase):
    def setUp(self):
        self.r = Rig(); self.p = self.r.drive()

    def test_gear_sequence_and_limits(self):
        r, seen = self.r, []
        for _ in range(7):
            r.press(UP); seen.append(r.out[4])
        self.assertEqual(seen, [1, 2, 3, 4, 5, 5, 5])
        seen = []
        for _ in range(9):
            r.press(DOWN); seen.append(r.out[4])
        self.assertEqual(seen, [4, 3, 2, 1, 0, 6, 6, 6, 6])
        r.mapper.s["fast_reverse"] = True
        r.press(DOWN); self.assertEqual(r.out[4], 7)

    def test_reverse_gives_negative_drive(self):
        self.r.press(DOWN); self.r.pedal(gas=1)
        self.assertEqual(self.r.out[4], 6); self.assertEqual(self.r.out[1], -1000)

    def test_neutral_never_drives_and_gas_blocks_leaving_it(self):
        r = self.r
        r.pedal(gas=1); self.assertEqual(r.out[1], 0)
        r.press(UP); self.assertEqual(r.out[4], 0)
        self.assertIn("Lift", r.mapper.current_notice())
        r.press(DOWN); self.assertEqual(r.out[4], 0)
        r.pedal(gas=0); r.press(UP); self.assertEqual(r.out[4], 1)
        r.pedal(gas=1); r.press(UP); self.assertEqual(r.out[4], 2)      # upshift with gas is fine

    def test_both_paddles_is_neutral(self):
        r = self.r
        for _ in range(3): r.press(UP)
        r.base.buttons[UP] = r.base.buttons[DOWN] = True; r.tick(0.1)
        self.assertEqual(r.out[4], 0)
        r.base.buttons[UP] = r.base.buttons[DOWN] = False; r.tick(0.1)
        self.assertEqual(r.out[4], 0)

    def test_paddle_bounce_is_one_shift(self):
        r = self.r
        for on in (True, False, True, False, True):
            r.base.buttons[UP] = on; r.tick(0.02)
        r.base.buttons[UP] = False; r.tick(0.1)
        self.assertEqual(r.out[4], 1)

    def test_steering_uses_chosen_range(self):
        r = self.r
        r.turn(-0.2); self.assertEqual(r.out[0], -1000)
        r.turn(0.22); self.assertEqual(r.out[0], 1000)
        r.turn(0.9); self.assertEqual(r.out[0], 1000)
        r.turn(0.01); self.assertEqual(r.out[0], 0)
        r.turn(0.115); self.assertTrue(400 < r.out[0] < 600)

    def test_untouched_pedals_after_replug_are_released(self):
        fresh = make()                              # placeholder 0.0 on every axis
        m = controls.Mapper(self.p)
        self.assertEqual(m.read({fresh.key: fresh}), (0, 0, 0, 0, 0, 0))

    def test_paddle_held_at_start_does_not_shift(self):
        m = controls.Mapper(self.p)
        self.r.base.buttons[UP] = True
        self.assertEqual(m.read(self.r.devs)[4], 0)
        self.assertEqual(m.read(self.r.devs)[4], 0)

    def test_values_fit_the_packet(self):
        self.r.press(UP); self.r.pedal(gas=1, brake=1)
        self.assertEqual(len(protocol.pack_drive(1, *self.r.out)), protocol.DRIVE_SIZE)


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.r = Rig(); self.p = self.r.drive(); self.s = self.r.mapper.s

    def test_speed_limits(self):
        r = self.r
        self.s.update(top_speed=40, reverse_speed=30)
        r.press(UP); r.pedal(gas=1); self.assertEqual(r.out[1], 400)
        r.pedal(gas=0); r.press(DOWN); r.press(DOWN); r.pedal(gas=1)
        self.assertEqual((r.out[4], r.out[1]), (6, -600))      # car halves gear 6 -> 30%

    def test_ramp_builds_slowly_and_cuts_at_once(self):
        r = self.r; self.s["throttle_ramp"] = 1.0
        r.press(UP); r.pedal(gas=1, seconds=0.3)
        self.assertLess(r.out[1], 500)
        r.tick(1.0); self.assertEqual(r.out[1], 1000)
        r.pedal(gas=0, seconds=0.3); self.assertEqual(r.out[1], 0)

    def test_steering_tuning(self):
        r = self.r
        self.s["steer_limit"] = 50; r.turn(0.22); self.assertEqual(r.out[0], 500)
        self.s["steer_invert"] = True; r.tick(); self.assertEqual(r.out[0], -500)
        self.s.update(steer_invert=False, steer_limit=100, steer_sens=200)
        r.turn(0.12); self.assertEqual(r.out[0], 1000)

    def test_simple_gearbox(self):
        r = self.r; self.s["gearbox"] = "auto"
        r.press(UP); self.assertEqual(r.out[4], 5)
        r.press(UP); self.assertEqual(r.out[4], 5)
        r.press(DOWN); self.assertEqual(r.out[4], 0)

    def test_switching_gearbox_mid_gear_goes_to_neutral(self):
        r = self.r; r.press(UP); r.press(UP); r.pedal(gas=1)
        self.s["gearbox"] = "auto"; r.tick(); self.assertEqual(r.out[4], 0); self.assertEqual(r.out[1], 0)

    def test_every_value_is_validated(self):
        self.assertEqual(settings.clean("top_speed", 900), 100)
        for k, v in (("top_speed", "fast"), ("top_speed", True), ("top_speed", float("nan")), ("hud", 1),
                     ("quality", "4k"), ("car_ip", "hello"), ("nope", 1)):
            with self.assertRaises(ValueError, msg=k):
                settings.clean(k, v)
        for p in settings.PRESETS.values():
            for k, v in p["values"].items():
                self.assertEqual(settings.clean(k, v), v)


class RelearnTests(unittest.TestCase):
    def setUp(self):
        self.r = Rig(); self.p = self.r.drive(); self.w = self.r.wiz; self.w.current = self.p

    def learn(self, what):
        self.w.command("learn:" + what); self.r.tick()

    def test_one_button(self):
        self.learn("headlights"); self.r.press(9)
        self.assertFalse(self.w.active)
        self.assertEqual(self.w.result["buttons"]["headlights"]["btn"], 9)
        self.assertEqual(self.w.result["gas"], self.p["gas"])

    def test_button_moves_between_actions_but_not_from_paddles(self):
        self.learn("hud"); self.r.hat(1, 0)
        self.assertIsNone(self.w.result["trim"]["right"])
        self.learn("hud"); self.r.press(UP)
        self.assertTrue(self.w.active); self.assertIn("paddle", self.w.error)

    def test_pedal_and_steering(self):
        self.learn("gas"); self.r.pedal(gas=0.5); self.r.pedal(gas=0); self.r.tick(0.6)
        self.assertEqual(self.w.result["gas"]["axis"], GAS)
        self.assertGreater(self.w.result["gas"]["full"], -0.1)
        self.learn("steer"); self.r.turn(-0.5); self.w.command("confirm")
        self.r.turn(0.5); self.w.command("confirm"); self.r.turn(0); self.w.command("confirm")
        self.assertAlmostEqual(self.w.result["steer"]["right"], 0.5, 2)

    def test_clear(self):
        self.w.command("clear:trim_left"); self.assertIsNone(self.w.result["trim"]["left"])
        self.w.result = None
        self.w.command("clear:gas"); self.assertIsNone(self.w.result)

    def test_action_events(self):
        self.learn("look_back"); self.r.press(9)
        r = self.r; r.mapper = controls.Mapper(self.w.result, clock=lambda: r.t); r.tick()
        r.press(9)
        self.assertEqual(r.mapper.take_actions(), [("look_back", True), ("look_back", False)])


class ProfileTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.old, controls.PATH = controls.PATH, os.path.join(self.dir.name, "controls.json")

    def tearDown(self):
        controls.PATH = self.old
        self.dir.cleanup()

    def test_save_load_choose(self):
        r = Rig(usb_pedals=True); p = r.drive()
        self.assertEqual(controls.choose_profile(r.devs, [])[2], True)
        controls.save_profile(p); controls.save_profile(p)
        saved = controls.load_profiles()
        self.assertEqual(len(saved), 1)
        self.assertEqual(controls.choose_profile(r.devs, saved)[0], p)
        no_pedals = {k: d for k, d in r.devs.items() if not k.startswith("ped")}
        got, problem, setup = controls.choose_profile(no_pedals, saved)
        self.assertIsNone(got); self.assertIn("pedal", problem); self.assertFalse(setup)
        self.assertIn("off", controls.choose_profile({}, saved)[1])

    def test_corrupt_file_is_ignored(self):
        with open(controls.PATH, "w") as f:
            f.write("{nope")
        self.assertEqual(controls.load_profiles(), [])

    def test_clubsport_works_without_setup(self):
        """Exactly what the owner's base reports in Windows: two controllers, one name."""
        n = "FANATEC ClubSport Wheel Base V2.5"
        twin, base = make("g|12|63|4", n, 12, 63, 4), make("g|8|108|1", n, 8, 108, 1)
        for a in (1, 4, 5, 6):
            set_axis(base, a, 1.0)
        devs = {d.key: d for d in (twin, base)}
        p, problem, setup = controls.choose_profile(devs, [])
        self.assertEqual((problem, setup, p["steer"]["dev"]), ("", False, base.key))
        t = [0.0]
        m = controls.Mapper(p, clock=lambda: t[0])
        self.assertEqual(m.read(devs), (0, 0, 0, 0, 0, 0))
        base.buttons[4] = True; t[0] = 1; self.assertEqual(m.read(devs)[4], 1)
        set_axis(base, 1, -1.0); set_axis(base, 0, 0.2)
        self.assertEqual(m.read(devs)[:2], (1000, 1000))

    def test_g29_still_works_without_setup(self):
        g = make(key="g29", name="Logitech G HUB G29 Driving Force Racing Wheel USB", axes=4, buttons=25)
        p, _, setup = controls.choose_profile({"g29": g}, [])
        self.assertFalse(setup)
        m = controls.Mapper(p)
        set_axis(g, 1, 1.0); set_axis(g, 1, -1.0); g.buttons[13] = True
        self.assertEqual(m.read({"g29": g})[1:5:3], (1000, 2))


if __name__ == "__main__":
    unittest.main()
