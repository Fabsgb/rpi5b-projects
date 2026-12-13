#
# Copyright (C) 2026  Fabsgb (https://github.com/Fabsgb, https://codeberg.org/Fabsgb)
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as
# published by the Free Software Foundation, either version 3 of the
# License, or (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.
#
import importlib.util
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "ka3005p_app", ROOT / "KA3005P-remote" / "app.py"
)
APP = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(APP)


class SettingsConfigTests(TestCase):
    def setUp(self):
        self.settings_path = APP.SETTINGS_PATH
        self.saved_settings = dict(APP.SAVED_SETTINGS)
        self.cfg = dict(APP.CFG)
        self.protection = dict(APP.PROT)
        self.active_slot = APP.ACTIVE_SLOT
        self.slots = {
            slot_id: {**slot, "settings": dict(slot["settings"])}
            for slot_id, slot in APP.SLOTS.items()
        }

    def tearDown(self):
        APP.SETTINGS_PATH = self.settings_path
        APP.SAVED_SETTINGS.clear()
        APP.SAVED_SETTINGS.update(self.saved_settings)
        APP.CFG.clear()
        APP.CFG.update(self.cfg)
        APP.PROT.clear()
        APP.PROT.update(self.protection)
        APP.ACTIVE_SLOT = self.active_slot
        APP.SLOTS = self.slots

    def test_saves_and_reapplies_settings_without_enabling_output(self):
        class FakePSU:
            def __init__(self):
                self.commands = []

            def io(self, command):
                self.commands.append(command)

        with TemporaryDirectory() as temp_dir:
            APP.SETTINGS_PATH = Path(temp_dir) / "config.json"
            APP.SAVED_SETTINGS = {}
            APP.save_settings(
                voltage=12.34,
                current=1.234,
                ovp_value=20.0,
                ocp_value=2.5,
                ovp=True,
                ocp=False,
                beep=True,
                sample_ms=500,
            )
            active, slots = APP.load_slots(APP.SETTINGS_PATH, 30, 5)
            loaded = slots[active]["settings"]
            self.assertEqual(json.loads(APP.SETTINGS_PATH.read_text())["slots"][active]["settings"], loaded)

            APP.SAVED_SETTINGS = loaded
            APP.CFG = {"read_only": False}
            psu = FakePSU()
            APP.restore_settings(psu)

        self.assertEqual(
            psu.commands,
            [
                "OUT0",
                "VSET1:12.34",
                "ISET1:1.234",
                "OVP1:20.00",
                "OCP1:2.500",
                "OVP1",
                "OCP0",
                "BEEP1",
            ],
        )

    def test_rejects_saved_settings_outside_current_software_limits(self):
        with TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "config.json"
            path.write_text('{"voltage": 12.0}')
            with self.assertRaisesRegex(ValueError, "between 0 and 10 V"):
                APP.load_settings(path, 10, 5)

    def test_load_slots_migrates_existing_single_profile_config(self):
        with TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "config.json"
            path.write_text('{"voltage": 9.0, "sample_ms": 500}')
            active, slots = APP.load_slots(path, 30, 5)

        self.assertEqual(active, "default")
        self.assertEqual(slots["default"]["name"], "Default")
        self.assertEqual(
            slots["default"]["settings"], {"voltage": 9.0, "sample_ms": 500}
        )

    def test_read_only_startup_does_not_send_supply_commands(self):
        class FakePSU:
            def io(self, command):
                self.fail(f"unexpected command: {command}")

        APP.SAVED_SETTINGS = {"voltage": 12.0}
        APP.CFG = {"read_only": True}
        APP.restore_settings(FakePSU())

    def test_create_and_rename_slots_persist_the_active_profile(self):
        with TemporaryDirectory() as temp_dir:
            APP.SETTINGS_PATH = Path(temp_dir) / "config.json"
            APP.ACTIVE_SLOT = "default"
            APP.SLOTS = {"default": {"name": "Default", "settings": {"voltage": 5.0}}}
            APP.SAVED_SETTINGS = {"voltage": 5.0}
            created = APP.manage_slots(APP.SlotBody(action="create", name="Bench"))
            new_id = created["active_slot"]
            self.assertNotEqual(new_id, "default")
            self.assertEqual(APP.SAVED_SETTINGS, {"voltage": 5.0})

            renamed = APP.manage_slots(
                APP.SlotBody(action="rename", slot_id=new_id, name="Low voltage")
            )
            self.assertEqual(
                next(slot["name"] for slot in renamed["slots"] if slot["id"] == new_id),
                "Low voltage",
            )
            loaded_id, loaded = APP.load_slots(APP.SETTINGS_PATH, 30, 5)
            self.assertEqual(loaded_id, new_id)
            self.assertEqual(loaded[new_id]["name"], "Low voltage")

    def test_switching_slots_activates_and_applies_selected_settings(self):
        APP.ACTIVE_SLOT = "first"
        APP.SLOTS = {
            "first": {"name": "First", "settings": {"voltage": 5.0, "sample_ms": 250}},
            "second": {"name": "Second", "settings": {"voltage": 12.0, "sample_ms": 500}},
        }
        APP.SAVED_SETTINGS = dict(APP.SLOTS["first"]["settings"])
        APP.CFG = {"read_only": False, "sample_ms": 250}
        with TemporaryDirectory() as temp_dir:
            APP.SETTINGS_PATH = Path(temp_dir) / "config.json"
            with patch.object(APP, "run", return_value={"output": False}) as run:
                result = APP.manage_slots(
                    APP.SlotBody(action="switch", slot_id="second")
                )
            active, slots = APP.load_slots(APP.SETTINGS_PATH, 30, 5)

        self.assertEqual(run.call_count, 1)
        self.assertEqual(result["active_slot"], "second")
        self.assertEqual(APP.SAVED_SETTINGS["voltage"], 12.0)
        self.assertEqual(APP.CFG["sample_ms"], 500)
        self.assertEqual(active, "second")
        self.assertEqual(slots["second"]["settings"]["voltage"], 12.0)

    def test_deleting_active_slot_activates_another_and_keeps_output_off(self):
        class FakePSU:
            def __init__(self):
                self.commands = []

            def io(self, command):
                self.commands.append(command)

        APP.ACTIVE_SLOT = "remove"
        APP.SLOTS = {
            "remove": {"name": "Remove", "settings": {"voltage": 5.0}},
            "keep": {"name": "Keep", "settings": {"voltage": 12.0}},
        }
        APP.SAVED_SETTINGS = dict(APP.SLOTS["remove"]["settings"])
        APP.CFG = {"read_only": False, "sample_ms": 250}
        psu = FakePSU()
        with TemporaryDirectory() as temp_dir:
            APP.SETTINGS_PATH = Path(temp_dir) / "config.json"
            with patch.object(APP, "run", side_effect=lambda fn: fn(psu)), patch.object(
                APP, "state", return_value={"output": False}
            ):
                result = APP.manage_slots(
                    APP.SlotBody(action="delete", slot_id="remove")
                )
            active, slots = APP.load_slots(APP.SETTINGS_PATH, 30, 5)

        self.assertEqual(psu.commands, ["OUT0", "VSET1:12.00"])
        self.assertEqual(result["active_slot"], "keep")
        self.assertEqual(active, "keep")
        self.assertEqual(list(slots), ["keep"])

    def test_cannot_delete_the_last_slot(self):
        APP.ACTIVE_SLOT = "only"
        APP.SLOTS = {"only": {"name": "Only", "settings": {}}}
        APP.SAVED_SETTINGS = {}
        with self.assertRaises(APP.HTTPException) as error:
            APP.manage_slots(APP.SlotBody(action="delete", slot_id="only"))

        self.assertEqual(error.exception.status_code, 409)
