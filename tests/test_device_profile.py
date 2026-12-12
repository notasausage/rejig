"""The phone's own Home Screen grid: read with the layout, shown to the editor and the MCP
companion, and a write refused when it is not the 4x6 grid everything else assumes."""

import tempfile
import unittest
import unittest.mock
from pathlib import Path

from ios_homescreen import api
from ios_homescreen.device import Device, model_name
from ios_homescreen.model import describe
from ios_homescreen.state import DEFAULT_GRID, grid_profile, grid_supported, same_layout, to_payload
from ios_homescreen.ui.demo import DemoDevice
from ios_homescreen.workflow import Timing, WorkflowError, apply_state

FAST = Timing(read_timeout=2, write_timeout=1, verify_attempts=2, verify_interval=0)

# What an iPhone Duo (iPhone19,4, iOS 27.2.1) answered, folded and unfolded alike.
DUO_METRICS = {
    "homeScreenHeight": 678.0,
    "homeScreenIconColumns": 4,
    "homeScreenIconDockMaxCount": 4,
    "homeScreenIconFolderColumns": 3,
    "homeScreenIconFolderMaxPages": 15,
    "homeScreenIconFolderRows": 3,
    "homeScreenIconHeight": 60.0,
    "homeScreenIconMaxPages": 15,
    "homeScreenIconRows": 6,
    "homeScreenIconWidth": 60.0,
    "homeScreenWidth": 466.0,
}


class Phone(DemoDevice):
    def __init__(self, metrics):
        super().__init__(delay=0)
        self.metrics = metrics

    async def icon_metrics(self):
        return self.metrics


class OldPhone(DemoDevice):
    """A device without icon_metrics at all, as before this change."""

    icon_metrics = None


def moved_dock(state):
    dock, *pages = state
    return [list(reversed(dock)), *pages]


class DemoDuoTest(unittest.IsolatedAsyncioTestCase):
    async def test_demo_can_pretend_to_be_an_iphone_duo(self):
        duo = DemoDevice(delay=0, duo=True)
        read = await api.read_device(duo)
        view = describe(read)
        self.assertEqual(view["device"]["model"], "iPhone Duo")
        grid = view["limits"]["grid"]
        self.assertEqual((grid["page_width"], grid["page_height"]), (466.0, 678.0))
        self.assertTrue(grid_supported(grid))

    async def test_demo_is_a_plain_iphone_by_default(self):
        with unittest.mock.patch.dict("os.environ", {}, clear=False) as env:
            env.pop("REJIG_DEMO_DEVICE", None)
            view = describe(await api.read_device(DemoDevice(delay=0)))
        self.assertNotEqual(view["device"]["model"], "iPhone Duo")
        self.assertEqual(view["limits"]["grid"]["page_width"], 390.0)

    def test_environment_turns_demo_into_a_duo(self):
        with unittest.mock.patch.dict("os.environ", {"REJIG_DEMO_DEVICE": "duo"}):
            self.assertTrue(DemoDevice(delay=0).duo)


class GridProfileTest(unittest.TestCase):
    def test_duo_answer_is_the_supported_grid_with_its_page_size(self):
        grid = grid_profile(DUO_METRICS)
        self.assertEqual(grid["source"], "device")
        self.assertEqual((grid["columns"], grid["rows"], grid["dock_slots"]), (4, 6, 4))
        self.assertEqual((grid["page_width"], grid["page_height"]), (466.0, 678.0))
        self.assertEqual(grid["max_pages"], 15)
        self.assertTrue(grid_supported(grid))

    def test_no_or_unusable_answer_falls_back_to_the_default(self):
        for metrics in (None, {}, "nope", {"homeScreenIconColumns": 5}, {**DUO_METRICS, "homeScreenIconRows": True}):
            with self.subTest(metrics=metrics):
                grid = grid_profile(metrics)
                self.assertEqual(grid, {**DEFAULT_GRID, "source": "default"})
                self.assertTrue(grid_supported(grid))

    def test_another_grid_is_not_supported(self):
        for key, value in (("homeScreenIconColumns", 5), ("homeScreenIconRows", 4),
                           ("homeScreenIconDockMaxCount", 6), ("homeScreenIconFolderColumns", 4)):
            with self.subTest(key=key):
                self.assertFalse(grid_supported(grid_profile({**DUO_METRICS, key: value})))

    def test_duo_has_a_name(self):
        self.assertEqual(model_name("iPhone19,4"), "iPhone Duo")


class FakeSpringBoard:
    def __init__(self, answer=None, fail=False):
        self.answer, self.fail, self.closed = answer, fail, False

    async def connect(self):
        pass

    async def get_homescreen_icon_metrics(self):
        if self.fail:
            raise ConnectionError("no answer")
        return self.answer

    async def close(self):
        self.closed = True


class DeviceMetricsTest(unittest.IsolatedAsyncioTestCase):
    async def test_device_returns_the_answer_or_none(self):
        board = FakeSpringBoard(DUO_METRICS)
        device = Device(object(), springboard_factory=lambda _: board)
        self.assertEqual(await device.icon_metrics(), DUO_METRICS)
        self.assertTrue(board.closed)
        for board in (FakeSpringBoard(fail=True), FakeSpringBoard("not a dict"), object()):
            with self.subTest(board=board):
                device = Device(object(), springboard_factory=lambda _, b=board: b)
                self.assertIsNone(await device.icon_metrics())

    async def test_read_keeps_the_metrics_and_describe_shows_the_grid(self):
        read = await api.read_device(Phone(DUO_METRICS))
        self.assertEqual(read["icon_metrics"], DUO_METRICS)
        grid = describe(read)["limits"]["grid"]
        self.assertEqual((grid["source"], grid["page_width"]), ("device", 466.0))

    async def test_read_from_a_device_without_icon_metrics(self):
        read = await api.read_device(OldPhone(delay=0))
        self.assertNotIn("icon_metrics", read)

    async def test_read_without_metrics_describes_the_default_grid(self):
        phone = Phone(None)
        read = await api.read_device(phone)
        self.assertNotIn("icon_metrics", read)
        self.assertEqual(describe(read)["limits"]["grid"]["source"], "default")


class WriteGuardTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.backups = Path(self.enterContext(tempfile.TemporaryDirectory()))

    async def apply(self, phone):
        target = to_payload(moved_dock(phone._state))
        result = await apply_state(phone, target, backup_dir=self.backups, timing=FAST)
        return result, target

    async def test_supported_grid_writes(self):
        for metrics in (DUO_METRICS, None):
            with self.subTest(metrics=metrics):
                phone = Phone(metrics)
                result, target = await self.apply(phone)
                self.assertTrue(result.ok)
                self.assertTrue(same_layout(phone._state, target))

    async def test_device_without_icon_metrics_writes_as_before(self):
        phone = OldPhone(delay=0)
        result, target = await self.apply(phone)
        self.assertTrue(result.ok)
        self.assertEqual(phone.writes, 1)

    async def test_other_grid_is_refused_before_backup_or_write(self):
        phone = Phone({**DUO_METRICS, "homeScreenIconColumns": 5, "homeScreenIconRows": 4})
        with self.assertRaises(WorkflowError) as caught:
            await self.apply(phone)
        self.assertEqual(caught.exception.code, "unsupported_grid")
        self.assertIn("5 columns by 4 rows", str(caught.exception))
        self.assertEqual(phone.writes, 0)
        self.assertEqual(list(self.backups.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
