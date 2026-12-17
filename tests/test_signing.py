"""scripts/signing.sh: which identity the build signs with. A fake `security` on PATH prints canned
`find-identity` output; nothing touches the real keychain."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PREFERRED = "9628493BE2C2AA63333D97EFD885E9A7D2D00842"
EMAIL = "55FF22D8C38190FDD0B6B4973646C393CD28BD55"
OTHER = "1111111111111111111111111111111111111111"


def pick(listing: str, env: dict | None = None) -> str:
    with tempfile.TemporaryDirectory() as d:
        fake = Path(d) / "security"
        fake.write_text("#!/bin/bash\ncat <<'EOF'\n" + listing + "\nEOF\n")
        fake.chmod(0o755)
        e = {k: v for k, v in os.environ.items() if k != "SAARTHI_SIGN_SHA1"}
        e.update(PATH=f"{d}:{os.environ['PATH']}", **(env or {}))
        out = subprocess.run(["bash", "-c", f"source {ROOT / 'scripts/signing.sh'}; pick_identity"],
                             capture_output=True, text=True, env=e, check=True).stdout
    return out.rstrip("\n")


class PickIdentity(unittest.TestCase):
    def test_prefers_the_named_sha1_even_when_listed_second(self):
        listing = (f'  1) {EMAIL} "Apple Development: someone@example.com (9T32G8K22K)"\n'
                   f'  2) {PREFERRED} "Apple Development: Dikshant Rajput (82B8AZUCZ6)"\n'
                   "     2 valid identities found")
        self.assertEqual(pick(listing), f"{PREFERRED}\tApple Development: Dikshant Rajput (82B8AZUCZ6)")

    def test_skips_identities_named_with_an_email_address(self):
        listing = (f'  1) {EMAIL} "Apple Development: someone@example.com (9T32G8K22K)"\n'
                   f'  2) {OTHER} "saarthi-dev"\n'
                   "     2 valid identities found")
        self.assertEqual(pick(listing), f"{OTHER}\tsaarthi-dev")

    def test_only_an_email_identity_means_ad_hoc(self):
        listing = f'  1) {EMAIL} "Apple Development: someone@example.com (9T32G8K22K)"\n     1 valid identities found'
        self.assertEqual(pick(listing), "-")

    def test_no_identities_means_ad_hoc(self):
        self.assertEqual(pick("     0 valid identities found"), "-")

    def test_override_by_environment(self):
        listing = (f'  1) {OTHER} "Developer ID Application: Someone (TEAM123456)"\n'
                   f'  2) {PREFERRED} "Apple Development: Dikshant Rajput (82B8AZUCZ6)"')
        self.assertEqual(pick(listing, {"SAARTHI_SIGN_SHA1": OTHER}),
                         f"{OTHER}\tDeveloper ID Application: Someone (TEAM123456)")

    def test_build_script_uses_the_picker_and_warns_loudly_on_ad_hoc(self):
        s = (ROOT / "scripts/build_app.sh").read_text()
        self.assertIn('source "$ROOT/scripts/signing.sh"', s)
        self.assertIn("pick_identity", s)
        self.assertIn("RESET", s)                                  # the loud ad-hoc warning
        self.assertIn('--identifier "$PY_ID"', s)                  # the bundled python, same identity
        self.assertIn("NSAppleEventsUsageDescription", s)
        self.assertIn("NSCalendarsFullAccessUsageDescription", s)


if __name__ == "__main__":
    unittest.main()
