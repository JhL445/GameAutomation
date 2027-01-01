"""Offline checks only. No real window, input process or game preferences."""

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipIf
from unittest.mock import Mock, patch

from ext_intf import LaunchError, Manager, VisualInterface
from ext_intf.control import Command, InputController
from ext_intf.reference import MODEL, UHD, client_point, model_frame, reference_frame
from visual_processing.games.starrail import check_layout
from visual_processing.trace import load_sample, record_frame
from tests.test_visual_control import GAME, frame, np, cv2

AREA = (0, 0, 3840, 2160)


def source():
    native = frame(
        client_size=UHD,
        client_rect=AREA,
        window_rect=AREA,
        dpi=168,
        dpi_scale=1.75,
        monitor="DISPLAY1",
        display_layout=(("DISPLAY1", True, AREA),),
    )
    pixels = np.zeros((2160, 3840, 4), dtype=np.uint8)
    pixels[400:402, 200:202] = (7, 11, 23, 255)
    pixels.flags.writeable = False
    return replace(native, pixels=pixels)


@skipIf(cv2 is None, "capture dependencies unavailable")
class ReferenceTests(TestCase):
    def test_identity_and_roundtrip(self):
        original = source()
        reduced = reference_frame(original)
        self.assertIs(reduced.window, original.window)
        self.assertEqual(reduced.metadata()["client_size"], UHD)
        self.assertEqual(reduced.metadata()["image_size"], MODEL)
        self.assertFalse(reduced.pixels.flags.writeable)
        self.assertEqual(reduced.pixels[200, 100].tolist(), [7, 11, 23, 255])
        self.assertIs(reference_frame(reduced), reduced)
        self.assertEqual(client_point(reduced, 100, 200), (200, 400))
        self.assertEqual(client_point(reduced, 1919, 1079), (3838, 2158))
        check_layout(reduced)
        with self.assertRaises(LaunchError):
            check_layout(original)
        with self.assertRaises(LaunchError):
            client_point(reduced, 1920, 200)

    def test_legacy_and_unsupported(self):
        small = replace(frame(), pixels=np.zeros((1080, 1920, 4), dtype=np.uint8))
        self.assertIs(reference_frame(small), small)
        self.assertNotIn("image_size", small.metadata())
        self.assertEqual(client_point(small, 123, 456), (123, 456))
        for changes in (
            dict(client_size=(3440, 1440)),
            dict(window_mode="windowed"),
            dict(is_minimized=True),
            dict(client_rect=AREA),
        ):
            with self.assertRaises(LaunchError):
                reference_frame(replace(small, window=replace(small.window, **changes)))

    def test_primary_session_rejects_a_different_display(self):
        manager = Manager.for_display(GAME, backend=Mock())
        self.assertEqual(GAME.monitor, "secondary")
        self.assertEqual(manager.p.monitor, "primary")
        with patch("ext_intf.visual_interface.FrameCapture") as factory:
            factory.return_value.read.side_effect = [source(), frame()]
            with VisualInterface(manager.p, reference_1080=True) as visual:
                self.assertEqual(visual.capture().reference_size, MODEL)
                with self.assertRaises(LaunchError) as error:
                    visual.capture()
                self.assertEqual(error.exception.code, "WRONG_DISPLAY")

    def test_native_call_coordinates_and_bounds(self):
        observed = reference_frame(source())
        controller = InputController(GAME, backend=Mock())
        controller._wm = Mock()
        controller._wm.get_info.return_value = observed.window
        controller._invoke = Mock(return_value=0)
        with patch(
            "ext_intf.control.permissions",
            return_value={"controller_integrity": 8192, "needs_elevation": False},
        ):
            for n, (action, box, expected) in enumerate(
                [
                    ("click_element", (90, 190, 110, 210), ["200", "400"]),
                    ("guide_up", None, ["896", "1350"]),
                    ("guide_down", None, ["896", "1350"]),
                ],
                start=1,
            ):
                view = replace(observed, frame_id=n)
                controller.perform(view, Command.for_frame(view, action, box))
                args = controller._invoke.call_args.args[0]
                self.assertEqual(args[9:11], ["3840", "2160"])
                self.assertEqual(args[-2:], expected)
            with self.assertRaises(LaunchError):
                controller.perform(
                    view, Command.for_frame(view, "click_element", (1920, 0, 1930, 10))
                )
            self.assertEqual(controller._invoke.call_count, 3)

    def test_display_role_and_native_size_are_independent_of_number(self):
        original = source()
        secondary = (-1920, 0, 0, 1080)
        layout = (("DISPLAY7", True, AREA), ("DISPLAY1", False, secondary))
        w = replace(original.window, monitor="DISPLAY7", display_layout=layout)
        raw = replace(original, window=w)
        self.assertEqual(model_frame(raw, "primary").reference_size, MODEL)
        with self.assertRaises(LaunchError):
            model_frame(raw, "secondary")
        with self.assertRaises(LaunchError):
            model_frame(replace(raw, window=replace(w, client_rect=(0, 0, 1920, 1080))), "primary")
        small = replace(
            frame(),
            window=replace(w, monitor="DISPLAY1", client_rect=secondary, client_size=MODEL),
            pixels=np.zeros((1080, 1920, 4), dtype=np.uint8),
        )
        self.assertIs(model_frame(small, "secondary"), small)
        with self.assertRaises(LaunchError):
            model_frame(small, "primary")

    def test_five_game_mapping_and_raw_uhd_refusal(self):
        original = source()
        for game, key in (
            ("starrail", "f4"),
            ("zzz", "f2"),
            ("wuthering", "wu_events_down"),
            ("wuthering", "wu_bag_tabs_down"),
            ("wuthering", "wu_reward_down"),
            ("genshin", "field_guide"),
            ("nte", "nte_guide"),
        ):
            with (
                self.subTest(game=game),
                patch(
                    "ext_intf.control.permissions",
                    return_value={"controller_integrity": 8192, "needs_elevation": False},
                ),
            ):
                raw = replace(original, window=replace(original.window, game=game))
                view = reference_frame(raw)
                c = InputController(replace(GAME, game=game, monitor="primary"), backend=Mock())
                c._wm = Mock()
                c._wm.get_info.return_value = raw.window
                c._invoke = Mock(return_value=0)
                with self.assertRaises(LaunchError):
                    c.reviewed_click(raw, 100, 200)
                c._invoke.assert_not_called()
                c.perform(view, Command.for_frame(view, "click_element", (90, 190, 110, 210)))
                self.assertEqual(c._invoke.call_args.args[0][-2:], ["200", "400"])
                view = replace(view, frame_id=100)
                c.perform(view, Command.for_frame(view, key))
                args = c._invoke.call_args.args[0]
                self.assertEqual(args[0], key)
                expected = {"wu_events_down": ["520", "1356"], "wu_bag_tabs_down": ["152", "1356"]}
                self.assertEqual(args[-2:], expected.get(key, ["0", "0"]))

    def test_unmigrated_game_cannot_click(self):
        native = source()
        game = replace(GAME, game="silverpalace")
        view = reference_frame(replace(native, window=replace(native.window, game=game.game)))
        controller = InputController(game, backend=Mock())
        controller._invoke = Mock()
        with self.assertRaises(LaunchError) as error:
            controller.reviewed_click(view, 123, 456)
        self.assertEqual(error.exception.code, "ACTION_DENIED")
        controller._invoke.assert_not_called()

    def test_physical_geometry_still_checked(self):
        observed = reference_frame(source())
        controller = InputController(GAME, backend=Mock())
        controller._wm = Mock()
        controller._wm.get_info.return_value = replace(observed.window, dpi=96)
        controller._invoke = Mock()
        with self.assertRaises(LaunchError) as error:
            controller.reviewed_click(observed, 123, 456)
        self.assertEqual(error.exception.code, "WINDOW_MOVING")
        controller._invoke.assert_not_called()

    def test_recorded_view_is_replay_only(self):
        observed = reference_frame(source())
        with TemporaryDirectory() as root:
            _, replay = load_sample(record_frame(observed, Path(root)))
        self.assertEqual(replay.window.client_size, UHD)
        self.assertEqual(replay.reference_size, MODEL)
        self.assertTrue(np.array_equal(replay.pixels, observed.pixels))
        check_layout(replay)
        with self.assertRaises(LaunchError) as error:
            Command.for_frame(replay, "click_element", (1, 2, 3, 4)).point(replay)
        self.assertEqual(error.exception.code, "REPLAY_FRAME")
