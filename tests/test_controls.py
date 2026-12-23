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


class Telemetry(unittest.TestCase):
    V3 = protocol.struct.pack(protocol.TELE_FMT_V3, 0x5A, 3, 7, 1, 1, 1, 0, -50, 120, 0, 0, 120, 50, 3, -48, 9, 190)

    def test_old_firmware_still_understood(self):
        t = protocol.parse_telemetry(self.V3)
        self.assertEqual((len(self.V3), t["seq"], t["escOff"], t["reset"], t["heap"]), (30, 7, 120, 9, 190))
        self.assertNotIn("dips", t)
        self.assertEqual(protocol.health_note(t), "")

    def test_new_fields(self):
        data = self.V3[:1] + b"\x04" + self.V3[2:] + protocol.struct.pack("<BBBBbI", 2, 70, 1, 200, 11, 3600)
        t = protocol.parse_telemetry(data)
        self.assertNotIn("fw", t)
        self.assertEqual([t[k] for k in ("reset", "dips", "power", "wifiDrops", "wifiReason", "tx", "up")],
                         [9, 2, 70, 1, 200, 11, 3600])

        data = data[:1] + b"\x05" + data[2:] + protocol.struct.pack("<hB3B", -200, 5, 3, 0, 1)
        t = protocol.parse_telemetry(data)
        self.assertEqual(len(data), protocol.TELE_SIZE)
        self.assertEqual([t[k] for k in ("ver", "up", "steerOff", "armed", "testing", "setupWifi", "fw")],
                         [5, 3600, -200, True, False, True, "3.0.1"])

    def test_same_power_on_an_old_car(self):
        """drive means exact power. A version 1 car multiplies it by the gear, so that is undone."""
        def sent(drive, gear):
            v, d, g = [protocol.struct.unpack(protocol.DRIVE_FMT, protocol.pack_drive(1, 0, drive, 0, 0, gear, 0, version=1))[i]
                       for i in (1, 4, 7)]
            self.assertEqual(v, 1)
            return d * g / 5 if g <= 5 else d
        self.assertEqual([sent(200, 1), sent(150, 2), sent(1000, 5), sent(-140, 6), sent(-350, 8)],
                         [200, 150, 1000, -140, -350])

    def test_wrong_size_or_version_ignored(self):
        for bad in (b"", b"\x5a", self.V3[:-1], self.V3 + b"\0" * 9, b"\x5a\x05" + self.V3[2:], b"\x5a\x06" + self.V3[2:]):
            self.assertIsNone(protocol.parse_telemetry(bad))


class LearnButtonForReal(unittest.TestCase):
    """The real input process: a learned button is saved and its window closed at once."""

    def test_saved_without_another_message(self):
        import json, multiprocessing as mp, queue, time
        from unittest import mock
        from rccar import wheel_reader
        row = {"key": "base|8|30|1", "name": "FANATEC ClubSport Wheel Base V2.5", "axes": [0.0, 1, 0, 0, 1, 1, 1, 0],
               "buttons": 30, "hats": 1, "down": [], "hat": [0, 0], "moved": [1, 4, 5, 6]}
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "w.json")

            def wheel(*down):
                with open(path + ".t", "w") as f:
                    json.dump([dict(row, down=list(down))], f)
                os.replace(path + ".t", path)
            wheel()
            events, commands = mp.Queue(), mp.Queue()
            with mock.patch.dict(os.environ, RC_FAKE_WHEEL=path, RC_STATE_DIR=os.path.join(tmp, "state")):
                p = mp.Process(target=wheel_reader.input_worker, daemon=True,
                               args=(mp.Array("i", 9), mp.Value("d", 0), events, commands))
                p.start()

            def wait(what, test, seconds):
                end = time.monotonic() + seconds
                while time.monotonic() < end:
                    try:
                        kind, value = events.get(timeout=0.05)
                    except queue.Empty:
                        continue
                    if test(kind, value):
                        return
                self.fail("never happened: " + what)
            try:
                wait("wheel ready", lambda k, v: k == "wheel" and v["ok"], 15)
                commands.put("learn:headlights")
                wait("window open", lambda k, v: k == "setup" and v["active"], 3)
                wheel(20)
                wait("saved", lambda k, v: k == "saved", 1)
                wait("window closed", lambda k, v: k == "setup" and not v["active"], 1)
                wait("bound", lambda k, v: k == "wheel" and v["bindings"]["headlights"] == "Button 21", 1)
            finally:
                p.terminate(); p.join()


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
        self.assertEqual(w.step, "trim_left")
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
        self.assertEqual(seen, [4, 3, 2, 1, 0, 6, 7, 7, 7])

    def test_two_reverse_gears(self):
        r, power = self.r, []
        r.press(DOWN); r.pedal(gas=1); power.append(r.out[1])
        r.press(DOWN); power.append(r.out[1])
        self.assertEqual((r.out[4], power), (7, [-350, -500]))
        r.pedal(gas=0.5); self.assertTrue(-280 < r.out[1] < -220)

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
        self.s.update(top_speed=40, reverse_slow=40)
        r.press(UP); r.pedal(gas=1); self.assertEqual(r.out[1], 80)          # 1st of 5 gears
        for _ in range(4): r.press(UP)
        self.assertEqual(r.out[1], 400)
        self.s.update(slow_mode=True, slow_speed=20); r.tick(); self.assertEqual(r.out[1], 200)
        self.s.update(slow_speed=80); r.tick(); self.assertEqual(r.out[1], 400)      # never faster than the limit
        r.pedal(gas=0)
        for _ in range(6): r.press(DOWN)
        r.pedal(gas=1); self.assertEqual((r.out[4], r.out[1]), (6, -400))

    def test_ramp_builds_slowly_and_cuts_at_once(self):
        r = self.r; self.s["throttle_ramp"] = 1.0
        r.press(UP); r.pedal(gas=1, seconds=0.3)
        self.assertLess(r.out[1], 100)
        r.tick(1.0); self.assertEqual(r.out[1], 200)
        r.pedal(gas=0, seconds=0.3); self.assertEqual(r.out[1], 0)

    def test_speed_hold(self):
        r, HOLD = self.r, 7
        r.mapper.p["buttons"] = {"cruise": {"dev": r.base.key, "btn": HOLD}, "neutral": {"dev": r.base.key, "btn": 11}}
        r.press(HOLD); self.assertIsNone(r.mapper.cruise, "nothing to hold while parked")
        r.press(UP); r.press(HOLD); self.assertIsNone(r.mapper.cruise)
        def hold():
            r.pedal(gas=1); r.press(HOLD); r.pedal(gas=0); self.assertEqual(r.out[1], 200, "holds")
        hold(); r.press(HOLD); self.assertEqual(r.out[1], 0, "same button")
        hold(); r.pedal(brake=0.3); r.pedal(brake=0); self.assertEqual(r.out[1], 0, "brake")
        hold(); r.press(UP); self.assertEqual(r.out[1], 0, "gear change"); r.press(DOWN); self.assertEqual(r.out[1], 0)
        hold(); r.press(11); self.assertEqual((r.out[4], r.out[1]), (0, 0), "stop button"); r.press(UP)
        hold(); self.s.update(slow_mode=True, slow_speed=10); r.tick(); self.assertEqual(r.out[1], 20, "a lower limit still counts")
        r.press(HOLD); r.press(DOWN); r.press(DOWN); r.pedal(gas=1); r.press(HOLD); r.pedal(gas=0)
        self.assertEqual((r.out[4], r.out[1]), (6, 0), "never in reverse")

    def test_arrow_keys(self):
        k = lambda **d: controls.keyboard_fields(d, {**self.s, "slow_speed": 40, "reverse_slow": 35})
        self.assertEqual(k(steer=0, gas=1)[1:], (400, 0, 0, 1, 0))
        self.assertEqual(k(steer=1, gas=-1), (1000, -350, 0, 0, 6, 0))
        self.assertEqual(k()[1:], (0, 0, 0, 0, 0))
        self.assertEqual(k(gas=1, brake=1)[1:3], (0, 1000))
        self.assertEqual(k(gas=99, steer="x")[1], 0)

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
        r.press(DOWN); self.assertEqual(r.out[4], 6)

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
        self.assertEqual(m.read(devs)[:2], (1000, 200))
        base.buttons[4] = False; base.buttons[6] = True; base.hats[0] = (1, 0); set_axis(base, 2, -1.0)
        flags = m.read(devs)[5]
        self.assertEqual((flags, m.take_actions(), m.look), (protocol.FLAG_TRIM_R, [("headlights", True)], (1.0, 0.0)))        # this stick is the other way round

    def test_open_menu_borrows_the_dpad(self):
        base = make("g|8|108|1", "FANATEC ClubSport Wheel Base V2.5", 8, 108, 1)
        devs = {base.key: base}
        m = controls.Mapper(controls.choose_profile(devs, [])[0]); m.read(devs); m.menu = True
        for hat, name in (((1, 0), "nav_right"), ((0, 1), "nav_up")):
            base.hats[0] = hat; self.assertEqual(m.read(devs)[5], 0); self.assertIn((name, True), m.take_actions())
            base.hats[0] = (0, 0); m.read(devs); self.assertEqual(m.take_actions(), [(name, False)])

    def test_wheel_stops_where_the_car_does(self):
        base = make("g|8|108|1", "FANATEC ClubSport Wheel Base V2.5", 8, 108, 1)
        devs, s = {base.key: base}, dict(settings.DEFAULTS)
        p = controls.choose_profile(devs, [])[0]
        self.assertEqual(controls.lock_degrees(p, devs, s), 180)
        self.assertEqual(controls.lock_degrees(p, devs, dict(s, steer_sens=200)), 90)
        self.assertEqual(controls.lock_degrees(p, devs, dict(s, steer_sens=40)), 450)
        self.assertEqual(controls.lock_degrees(p, devs, dict(s, wheel_stop=False)), 900)
        g = make(key="g29", name="Logitech G HUB G29 Driving Force Racing Wheel USB", axes=4, buttons=25)
        self.assertEqual(controls.lock_degrees(controls.choose_profile({"g29": g}, [])[0], {"g29": g}, s), 900)

    def test_setup_keeps_the_usual_buttons(self):
        """Doing the whole setup again must not empty the wheel's other buttons."""
        r = Rig(); r.base = make("g|8|108|1", axes=8, buttons=108); r.devs = {r.base.key: r.base}; r.pedals = r.base
        r.combined = False
        w = r.setup(); w.command("save")
        b = w.profile()["buttons"]
        self.assertEqual((b["photo"]["btn"], b["menu"]["btn"], b["zoom_in"]["dir"]), (0, 24, [0, 1]))
        self.assertIsNone(b["zoom_out"])                       # that direction is trim reset in this setup
        self.assertEqual(w.profile()["look"], {"dev": r.base.key, "x": 2, "y": 3, "flip": True})

    def test_g29_still_works_without_setup(self):
        g = make(key="g29", name="Logitech G HUB G29 Driving Force Racing Wheel USB", axes=4, buttons=25)
        p, _, setup = controls.choose_profile({"g29": g}, [])
        self.assertFalse(setup)
        m = controls.Mapper(p)
        set_axis(g, 1, 1.0); set_axis(g, 1, -1.0); g.buttons[13] = True
        self.assertEqual(m.read({"g29": g})[1:5:3], (400, 2))


class TurningCircle(unittest.TestCase):
    """The guide lines learn the car's real turning circle from the phone's gyro."""

    def drive(self, radius, steer, speed, half_seconds, noise=0.0, gear=1, wobble=0.0):
        import random
        from rccar.turning import TurnLearner
        random.seed(4); t, last = self.t if hasattr(self, "t") else TurnLearner(), None
        for _ in range(half_seconds):
            for i in range(8):
                t.telemetry({"link": True, "gear": gear, "steer": round(1000 * (steer + wobble * (i % 2)))})
            w = speed * abs(steer) / radius
            pull = (1 if steer > 0 else -1) * w * speed
            last = t.bend(abs(w + random.gauss(0, noise / 4)), pull + random.gauss(0, noise)) or last
        return last

    def test_finds_the_radius(self):
        self.assertAlmostEqual(self.drive(1.1, 1.0, 1.5, 20), 1.1, 2)
        self.assertAlmostEqual(self.drive(1.1, -0.6, 2.5, 20), 1.1, 2)                # left, half way, faster
        self.assertAlmostEqual(self.drive(1.1, 1.0, 1.5, 60, noise=0.6), 1.1, delta=0.15)      # a bumpy floor
        self.assertAlmostEqual(self.drive(0.6, 1.0, 1.2, 20, gear=6), 0.6, 2)

    def test_says_nothing_without_good_bends(self):
        self.assertIsNone(self.drive(1.1, 1.0, 1.5, 11), "too few")
        self.assertIsNone(self.drive(1.1, 0.2, 1.5, 40), "hardly steering")
        self.assertIsNone(self.drive(1.1, 1.0, 0.5, 40), "too slow")
        self.assertIsNone(self.drive(1.1, 0.7, 2.0, 40, wobble=0.3), "wheel still moving")
        self.assertIsNone(self.drive(1.1, 1.0, 1.5, 40, gear=0), "parked, or carried around by hand")


class LossWarningTests(unittest.TestCase):
    def test_only_while_driving_and_not_over_and_over(self):
        from rccar.wheel_feel import LossWarning
        w = LossWarning(); shakes = []
        def go(start, seconds, live, power):
            for i in range(round(seconds * 50)):
                if w.step(start + i / 50, live, power):
                    shakes.append(start + i / 50)
        go(0, 5, False, 0); go(5, 5, True, 0)
        for k in range(20):                                    # parked, connection comes and goes
            go(10 + k * 2, 1, False, 0); go(11 + k * 2, 1, True, 0)
        self.assertEqual(shakes, [])
        go(50, 5, True, 100); go(55, 1, False, 100); self.assertEqual(shakes, [55], "driving: once")
        go(56, 2, True, 100); go(58, 1, False, 100); self.assertEqual(shakes, [55], "not again right away")
        go(59, 20, True, -80); go(79, 1, False, -80); self.assertEqual(shakes, [55, 79], "reversing counts too")
        go(80, 30, True, 0); go(110, 1, False, 0); self.assertEqual(shakes, [55, 79], "stopped a while ago: quiet")


class WheelFeelTests(unittest.TestCase):
    """What is sent to a Fanatec base, and that it always ends up back to normal."""

    def setUp(self):
        from rccar import fanatec, wheel_feel
        self.sent = []
        self.base = fanatec.Base(lambda d: self.sent.append(d.hex()) or True, lambda: None)
        self.shared = [0] * wheel_feel.SIZE
        self.wf, self.shared[wheel_feel.WANT] = wheel_feel, 180
        self.feel = wheel_feel.Feel(self.base, self.shared)

    def test_range_display_and_lights(self):
        s, w = self.shared, self.wf
        s[w.LIVE], s[w.GEAR], s[w.POWER], s[w.FORCE] = 1, 7, -250, 50
        self.feel.step(1.0)
        self.assertEqual(s[w.HAVE], 180)
        self.assertIn("01f881b400000000", self.sent)                       # 180 degrees
        self.assertIn("01f8090102" + "00505b", self.sent)     # " r2"
        n = len(self.sent); self.feel.step(1.01); self.assertEqual(len(self.sent), n)    # nothing new: silent
        self.feel.step(5.0); self.assertGreater(len(self.sent), n)                       # said again later

    def test_never_pushes_by_itself(self):
        """The wheel may only be pushed for a short buzz: anything else made it vibrate in the middle."""
        s, w = self.shared, self.wf
        s[w.LIVE], s[w.FORCE] = 1, 100
        for i in range(400):
            self.feel.step(1 + i / 60)
        self.assertFalse([x for x in self.sent if x.startswith("0101")])
        self.feel.message(("buzz", 0.2), 8.0); self.feel.step(8.1)
        self.assertTrue([x for x in self.sent if x.startswith("0101")])
        self.feel.step(8.3); self.assertEqual(self.sent[-1], "0103080000000000")

    def pushes(self, start, seconds):
        self.sent.clear()
        for i in range(round(seconds * 66)):
            self.feel.step(start + i / 66)
        return [int(x[6:8], 16) - 128 for x in self.sent if x.startswith("010108")]

    def test_road_feel(self):
        s, w = self.shared, self.wf
        s[w.LIVE], s[w.GEAR], s[w.ROAD_FEEL] = 1, 1, 100
        self.assertEqual(self.pushes(1, 1), [], "smooth road: nothing")
        s[w.ROAD] = 100
        p = self.pushes(3, 2); self.assertTrue(p); self.assertEqual(max(p), w.ROAD_MAX); self.assertEqual(min(p), -w.ROAD_MAX)
        self.assertLess(abs(sum(p)) / len(p), 5, "both ways alike, so it doesn't steer")
        s[w.ROAD_FEEL] = 40; self.assertEqual(max(self.pushes(6, 1)), round(w.ROAD_MAX * .4))
        s[w.GEAR] = 0; self.assertEqual(self.pushes(8, 1), [], "never while parked"); self.assertEqual(self.feel.sent["push"][0], 0)
        s[w.GEAR], s[w.LIVE] = 1, 0; self.assertEqual(self.pushes(10, 1), [], "nor without the car")
        s[w.LIVE], s[w.ROAD_FEEL] = 1, 0; self.feel.message(("hit", 1), 12.0); self.assertEqual(self.pushes(12, 1), [], "off is off")

    def test_kicks_are_short(self):
        s, w = self.shared, self.wf
        s[w.LIVE], s[w.GEAR], s[w.ROAD_FEEL] = 1, 2, 100
        for kind, size in (("gear", w.KICK), ("hit", w.HIT)):
            self.feel.message((kind, 1), 20.0)
            p = self.pushes(20, 1); self.assertEqual((max(p), min(p)), (size, -size)); self.assertEqual(self.feel.sent["push"][0], 0)

    def test_restore(self):
        self.feel.step(1.0); self.sent.clear(); self.feel.restore()
        self.assertEqual(self.shared[self.wf.HAVE], 900)
        self.assertIn("01f8818403000000", self.sent)                       # 900 degrees
        self.assertIn("01f3000000000000", self.sent)                       # all forces off

    def test_wheel_switched_off(self):
        self.base._write = lambda d: False
        self.assertFalse(self.feel.step(1.0))
        self.assertEqual(self.shared[self.wf.HAVE], 900)

    def test_back_to_normal_when_the_app_is_killed(self):
        import multiprocessing as mp, subprocess, time
        with tempfile.TemporaryDirectory() as tmp:
            log = os.path.join(tmp, "w.json")
            code = ("import multiprocessing as mp, time, os\nfrom rccar import wheel_feel as f\n"
                    "if __name__ == '__main__':\n    c = mp.get_context('spawn'); s = f.make_shared(c); s[f.WANT] = 200\n"
                    "    mp.freeze_support(); p = c.Process(target=f.run, args=(s, c.Queue())); p.start(); time.sleep(60)\n")
            script = os.path.join(tmp, "app.py")
            with open(script, "w") as f:
                f.write(code)
            repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            p = subprocess.Popen([sys.executable, script], env=dict(os.environ, RC_FAKE_WHEEL=log, PYTHONPATH=repo))

            def wait(text, seconds):
                end = time.monotonic() + seconds
                while time.monotonic() < end:
                    try:
                        with open(log + ".sent") as f:
                            if text in f.read():
                                return True
                    except OSError:
                        pass
                    time.sleep(0.05)
                return False
            try:
                self.assertTrue(wait("01f881c800000000", 15), "range never set")
            finally:
                p.kill(); p.wait()
            self.assertTrue(wait("01f8818403000000", 5), "wheel left at 200 degrees")
            time.sleep(0.3)



class Hotspot(unittest.TestCase):
    CAR = {"state": "live", "gear": 0, "rssi": -78, "ip": "192.168.2.118"}

    def test_moves_a_parked_car_from_weak_wifi_only(self):
        from rccar.hotspot import car_should_move as move
        self.assertTrue(move(self.CAR, True, 20, 1e9))
        for change in ({"gear": 1}, {"gear": 6}, {"rssi": -55}, {"rssi": 0}, {"ip": "192.168.137.102"}, {"state": "failsafe"}):
            self.assertFalse(move({**self.CAR, **change}, True, 20, 1e9), change)
        self.assertFalse(move(self.CAR, False, 20, 1e9), "no hotspot")
        self.assertFalse(move(self.CAR, True, 5, 1e9), "only just parked")
        self.assertFalse(move(self.CAR, True, 20, 60), "asked a minute ago")
        self.assertFalse(move({}, True, 20, 1e9), "no car yet")



class CarBatteryEstimate(unittest.TestCase):
    def setUp(self):
        from rccar.battery import CarBattery
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "b.json")
        self.b = CarBattery(self.path)
        self.now, self.up = 1000.0, 5

    def tearDown(self):
        self.dir.cleanup()

    def drive(self, minutes, power=0, drv=1, reset=3, dt=0.5):
        for _ in range(int(minutes * 60 / dt)):
            self.now += dt; self.up += dt
            self.b.update({"up": int(self.up), "escOff": int(power * 500), "drv": drv, "reset": reset}, self.now, 1e9 + self.now)

    def restart(self, reset=1, away=5):
        self.now += away; self.up = 0
        self.drive(0.02, reset=reset)

    def test_unknown_until_it_was_charged(self):
        self.drive(1); self.assertFalse(self.b.status(1500)["known"])
        self.b.charged(1500); s = self.b.status(1500)
        self.assertEqual((s["known"], s["percent"], s["weak"]), (True, 100, False))

    def test_driving_empties_it_faster_than_waiting(self):
        self.b.charged(1500); self.drive(20); waiting = self.b.status(1500)
        self.assertGreaterEqual(waiting["percent"], 90)
        self.drive(20, 0.35); driving = self.b.status(1500)
        self.assertTrue(20 <= driving["percent"] <= 45, driving)
        self.assertLess(driving["minutes"], waiting["minutes"])
        self.drive(5, 0.35, drv=2); self.assertGreaterEqual(self.b.status(1500)["percent"], driving["percent"] - 5, "braking costs nothing")

    def test_carries_on_after_a_restart_of_the_app(self):
        from rccar.battery import CarBattery
        self.b.charged(1500); self.drive(15, 0.4); before = self.b.status(1500)["percent"]; self.b.save()
        self.b = CarBattery(self.path); self.up += 3600; self.now += 3600; self.drive(0.1)
        after = self.b.status(1500)["percent"]
        self.assertTrue(before - 25 <= after < before, "an hour switched on counts too")

    def test_cutting_out_means_empty_and_it_learns(self):
        self.b.charged(1500); self.drive(15, 0.35); self.restart(); self.assertFalse(self.b.weak, "once can be anything")
        self.restart(); s = self.b.status(1500); self.assertEqual((s["weak"], s["percent"]), (True, 0))
        self.b.charged(1500); self.assertFalse(self.b.weak)
        self.drive(7.5, 0.35); self.assertTrue(40 <= self.b.status(1500)["percent"] <= 60, self.b.status(1500))

    def test_switching_off_for_a_while_or_an_update_is_no_cut_out(self):
        self.b.charged(1500); self.drive(1)
        for _ in range(3): self.restart(away=600)
        for _ in range(3): self.restart(reset=3)
        self.assertFalse(self.b.weak)

    def test_a_bigger_battery_never_reads_empty_while_it_drives(self):
        self.b.charged(500)
        for _ in range(60):
            self.drive(1, 0.5); self.assertGreaterEqual(self.b.status(500)["percent"], 5)


if __name__ == "__main__":
    unittest.main()
