import re
import unittest
from pathlib import Path


ROOT = Path(__file__).parent


class CaddyAndDnsConfigTests(unittest.TestCase):
    def test_caddy_proxies_seerr_with_cloudflare_dns_challenge(self):
        config = (ROOT / "Caddyfile").read_text(encoding="utf-8")

        self.assertIn("https://seerr.server.edwinotten.com", config)
        self.assertIn("dns cloudflare {env.CLOUDFLARE_API_TOKEN}", config)
        self.assertIn("reverse_proxy seerr:5055", config)

    def test_coredns_wildcard_and_upstream_rules(self):
        config = (ROOT / "Corefile").read_text(encoding="utf-8")

        self.assertRegex(config, re.compile(r"template IN A \{[\s\S]*192\.168\.1\.25", re.MULTILINE))
        self.assertRegex(config, re.compile(r"template IN AAAA \{[\s\S]*rcode NOERROR", re.MULTILINE))
        self.assertIn("template ANY ANY", config)
        self.assertIn("rcode NXDOMAIN", config)
        self.assertIn("forward . 185.222.222.222 45.11.45.11", config)


if __name__ == "__main__":
    unittest.main()
