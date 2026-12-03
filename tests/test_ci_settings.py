import unittest
from pathlib import Path

from dataverse_pr import ci_settings
from dataverse_pr.ci_settings import CISettingsError

# A copy of IQSS/dataverse's .github/actions/start-dataverse-stack/action.yml (develop, a0791bba)
FIXTURE = (Path(__file__).parent / "fixtures" / "start-dataverse-stack.action.yml").read_text()


class ParseTest(unittest.TestCase):
    def test_reads_maven_properties_and_admin_settings(self):
        found = ci_settings.parse(FIXTURE)
        self.assertEqual(found.maven_properties, {
            "dataverse.feature.index-harvested-metadata-source": "true",
            "dataverse.oai.server.maxidentifiers": "2",
            "dataverse.oai.server.maxrecords": "2",
            "dataverse.feature.allow-locally-fair-data": "true",
        })
        self.assertEqual(found.admin_settings, {
            ":BuiltinUsersKey": "burrito",
            ":ProvCollectionEnabled": "true",
            ":AllowApiTokenLookupViaApi": "true",
            ":AllowSignUp": "true",
        })

    def test_skips_java_agents(self):
        self.assertNotIn("JAVA_AGENTS", ci_settings.parse(FIXTURE).maven_properties)

    def test_picks_up_a_new_setting_in_the_same_form(self):
        text = FIXTURE.replace('[":AllowSignUp"]="true"', '[":AllowSignUp"]="true"\n          [":NewOne"]="x"')
        self.assertEqual(ci_settings.parse(text).admin_settings[":NewOne"], "x")

    def test_renamed_step_fails(self):
        text = FIXTURE.replace("Configure Dataverse API Settings", "Apply settings")
        with self.assertRaisesRegex(CISettingsError, 'no step named "Configure Dataverse API Settings"'):
            ci_settings.parse(text)

    def test_rewritten_settings_fail(self):
        text = FIXTURE.replace('[":BuiltinUsersKey"]="burrito"', "").replace('[":ProvCollectionEnabled"]="true"', "") \
            .replace('[":AllowApiTokenLookupViaApi"]="true"', "").replace('[":AllowSignUp"]="true"', "")
        with self.assertRaisesRegex(CISettingsError, "Found no"):
            ci_settings.parse(text)

    def test_missing_flags_fail(self):
        text = FIXTURE.replace("-Ddataverse.", "-Dother.")
        with self.assertRaisesRegex(CISettingsError, r"no -Ddataverse\.\* properties"):
            ci_settings.parse(text)

    def test_errors_explain_what_to_do(self):
        with self.assertRaises(CISettingsError) as ctx:
            ci_settings.parse("runs: {steps: []}")
        self.assertIn("ci_settings.py", ctx.exception.hint)

    def test_invalid_yaml_fails(self):
        with self.assertRaisesRegex(CISettingsError, "isn't valid YAML"):
            ci_settings.parse("runs: [unclosed")


if __name__ == "__main__":
    unittest.main()
