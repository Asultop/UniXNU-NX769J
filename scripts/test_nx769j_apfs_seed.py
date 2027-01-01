"""Host-only regression tests for the D94AP volatile first-install inventory."""
import base64
import copy
from pathlib import Path
import plistlib
import tempfile
import unittest
import uuid

import nx769j_apfs_seed as seed


class SeedTests(unittest.TestCase):
    def setUp(self):
        self.locale = "mobile/Library/Preferences/.GlobalPreferences.plist"
        data = plistlib.dumps({"AppleLocale": "en_US", "AppleLanguages": ["en"]})
        self.source = {"mobile": dict(kind="d", uid=501, gid=501, mode=0o711),
                       self.locale: dict(kind="-", uid=501, gid=501, mode=0o644,
                                         data=base64.b64encode(data).decode())}
        self.actual = seed.first_install(self.source)
        for name in seed.EMPTY_DIRS:
            owner = 501 if name == "mobile/tmp" else 0
            self.actual[name] = dict(kind="d", uid=owner, gid=owner, mode=0o755)

    def test_locale_and_inventory(self):
        seed.check_objects(self.actual, self.source)
        prefs = plistlib.loads(base64.b64decode(self.actual[self.locale]["data"]))
        self.assertEqual(prefs["AppleLanguages"], ["en"])
        self.assertEqual(prefs["AppleLocale"], "en_US")
        self.assertIs(prefs["CAEnableDeepFramebuffer"], False)
        self.assertEqual(len(self.source), 2)

    def test_reject_extra_state_and_missing_file(self):
        for name in ("db/.sheng-staged-apps", "staged_system_apps", "extra",
                     "mobile/Library/Preferences/com.apple.migration.plist"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                seed.check_objects({**self.actual, name: {}}, self.source)
        del self.actual[self.locale]
        with self.assertRaises(ValueError):
            seed.check_objects(self.actual, self.source)

    def test_skip_setup_only(self):
        control = seed.first_install(self.source, skip_setup=False)
        full = seed.first_install(self.source)
        self.assertEqual(len(full.keys() - control.keys()), 4)
        self.assertTrue(all(full[k] == v for k, v in control.items()))
        prefix = "mobile/Library/Preferences/com.apple."
        def pref(name):
            item = full[prefix + name + ".plist"]
            self.assertEqual((item["uid"], item["gid"], item["mode"]), (501, 501, 0o644))
            return plistlib.loads(base64.b64decode(item["data"]))
        buddy = pref("purplebuddy")
        self.assertTrue(buddy["SetupDone"] and buddy["SetupFinishedAllSteps"])
        self.assertFalse(buddy["daemonizeNeedsToRun"])
        self.assertFalse(any(pref("purplebuddy.notbackedup").values()))
        self.assertFalse(any(pref("managedconfiguration.notbackedup").values()))
        self.assertEqual(pref("springboard"), {"MCForceShowCloudConfigurationUI": False})
        self.assertNotIn(prefix + "migration.plist", full)
        with self.assertRaises(ValueError):
            seed.check_objects(self.actual, self.source, skip_setup=False)

    def test_display_test_is_opt_in(self):
        full = seed.first_install(self.source)
        trial = seed.first_install(self.source, display_test=True)
        key = "mobile/Library/Preferences/com.apple.springboard.plist"
        self.assertEqual(set(full), set(trial))
        self.assertEqual([k for k in full if full[k] != trial[k]], [key])
        self.assertEqual(plistlib.loads(base64.b64decode(trial[key]["data"])), {
            "SBDisableAutoDim": True, "SBDontDimOrLockOnAC": True, "SBDisableIdleSleep": True,
            "MCForceShowCloudConfigurationUI": False})
        with self.assertRaises(ValueError):
            seed.check_objects(self.actual, self.source, display_test=True)
        seed.check_objects({**self.actual, key:trial[key]}, self.source, display_test=True)
        with self.assertRaises(ValueError):
            seed.first_install(self.source, skip_setup=False, display_test=True)

    def test_reject_wrong_metadata_or_contents(self):
        for name, key, value in [("mobile", "uid", 99), ("mobile", "gid", 99),
                                 ("mobile", "mode", 0o700), (self.locale, "data", "")]:
            items = copy.deepcopy(self.actual)
            items[name][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                seed.check_objects(items, self.source)

    def test_reject_changed_inventory(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "inventory"
            path.write_bytes(seed.encode(self.source))
            with self.assertRaises(ValueError):
                seed.load_verified(path)

    def test_bind_volume(self):
        def block(value):
            data = bytearray(4096)
            data[32:36] = b"APSB"
            data[240:256] = value.bytes
            return data

        value = uuid.UUID(int=42)
        text = str(value).upper()
        media = [(0, block(value))]
        with tempfile.TemporaryDirectory() as work:
            config, header = Path(work) / ".config", Path(work) / "owner-data-volume.h"
            config.write_text(f'CONFIG_XNU_OWNER_DATA_VOLUME_UUID="{text}"\n')
            header.write_text(f'#define XNU_OWNER_DATA_VOLUME_UUID "{text}"\n')
            self.assertEqual(seed.check_uuid(media, config, header), text)
            for invalid in ([], [(0, block(uuid.UUID(int=0)))],
                            media + [(4096, block(uuid.UUID(int=43)))]):
                with self.assertRaises(ValueError):
                    seed.check_uuid(invalid, config, header)
            header.write_text(header.read_text().replace(text, str(uuid.UUID(int=43))))
            with self.assertRaises(ValueError):
                seed.check_uuid(media, config, header)


if __name__ == "__main__":
    unittest.main()
