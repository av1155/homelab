import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import check_privacy as cp


# Joined from parts, so this file passes the check it tests.
def dotted(*parts: str) -> str:
    return ".".join(parts)


EMAIL = "someone" + "@" + "mail-provider.net"
INTERNAL_IP = dotted("10", "1", "2", "3")
PUBLIC_IP = dotted("93", "184", "216", "34")
IPV6 = "2600:1f18:" + "4d2::5"
MAC = "3c:22:fb:" + "4a:5b:6c"
INTERNAL_NAME = dotted("nas", "local")


class Rules(unittest.TestCase):
    def test_private_details_are_found(self) -> None:
        cases = {
            f"mail {EMAIL} now": "email-address",
            f"mail {EMAIL.upper()}": "email-address",
            f"user{'@'}example.com, {EMAIL}": "email-address",
            "someone" + "@" + "my-example.com": "email-address",
            "someone" + "@" + "example.com.mail-provider.net": "email-address",
            f"http://{INTERNAL_IP}:3001/": "internal-ipv4",
            f"inet {INTERNAL_IP}/24": "internal-ipv4",
            f"route {dotted('10', '1', '2', '0')}/28": "internal-ipv4",
            f"host {dotted('172', '16', '4', '9')}": "internal-ipv4",
            f"host {dotted('192', '168', '1', '20')}.": "internal-ipv4",
            f"host {dotted('100', '100', '3', '4')}": "internal-ipv4",
            f"the address is {PUBLIC_IP}.": "public-ipv4",
            f"allow {PUBLIC_IP}/32": "public-ipv4",
            f"{INTERNAL_IP} and {PUBLIC_IP}": "public-ipv4",
            f"{PUBLIC_IP} and {INTERNAL_IP}": "public-ipv4",
            f"listen [{IPV6}]:443": "ipv6-address",
            "prefix 2600:1f18:" + "4d2::/48": "ipv6-address",
            "inet6 fd" + "12:3456::1": "ipv6-address",
            "inet6 fe" + "80::1c2a:3bff:fe4d:5e6f/64": "ipv6-address",
            f"64 bytes from {IPV6}: icmp_seq=1": "ipv6-address",
            f"nas:{IPV6}": "ipv6-address",
            f"node1:{IPV6}": "ipv6-address",
            f"ether {MAC}": "mac-address",
            f"{MAC}: nas": "mac-address",
            f"mac:{MAC}": "mac-address",
            f"ether {MAC.replace(':', '-').upper()}": "mac-address",
            f"ssh root@{INTERNAL_NAME}": "internal-name",
            f"https://{dotted('grafana', 'home', 'arpa')}/": "internal-name",
            f"{dotted('nas', 'lan')} and more": "internal-name",
            f"ping {dotted('db', 'internal')}": "internal-name",
            f"*.{dotted('k8s', 'lan')}": "internal-name",
            f"*.{dotted('k8s', 'andreaventi', 'com')}": "internal-name",
            f"https://{dotted('status', 'andreaventi', 'com')}/": "internal-name",
        }
        for text, rule in cases.items():
            with self.subTest(text):
                self.assertIn(rule, cp.match_rules(text, []))

    def test_ordinary_text_passes(self) -> None:
        cases = (
            "git" + "@" + "github.com:owner/repo.git",
            "user" + "@" + "example.com",
            "Co-authored-by: x <1+x" + "@" + "users.noreply.github.com>",
            "uses: actions/checkout" + "@" + "v4",
            "systemctl status getty" + "@" + "tty1.service",
            "mDNS uses 224.0.0.251",
            "127.0.0.1, 0.0.0.0, 1.1.1.1 and 192.0.2.10",
            f"subnet {dotted('10', '1', '2', '0')}/24",
            f"trusted_proxies {dotted('172', '16', '0', '0')}/12",
            "Plex 1.43.6.11212",
            "listen [::]:80 and ::1",
            "documentation 2001:db8::1 and route fc00::/7",
            "resolver 2606:4700:4700::1111",
            "at 12:34:56, std::vector and a::b",
            "MD5:16:27:ac:a5:76:28:2d:36:63:1b:56:4d:eb:df:a6:48",
            "ff:ff:ff:ff:ff:ff and aa:bb:cc:dd:ee:ff",
            "db.default.svc.cluster.local and host.docker.internal",
            "~/.local/bin, settings.local.json and .env.local",
            "https://andreaventi.com and https://www.andreaventi.com/",
        )
        for text in cases:
            with self.subTest(text):
                self.assertEqual(cp.match_rules(text, []), set())


class Patterns(unittest.TestCase):
    def load(self, text: str) -> cp.Rules:
        return cp.load_patterns({cp.PATTERNS_ENV: text}, None)

    def test_comments_and_blank_lines_are_skipped(self) -> None:
        for start, end in (("", "\n"), ("\ufeff", "\r\n")):
            with self.subTest(repr(end)):
                patterns = self.load(f"{start}acme{end}# note{end}{end}widget co{end}")
                self.assertEqual(len(patterns), 2)
                self.assertEqual(cp.match_rules("a Widget Co", patterns), {"private-pattern-2"})
                self.assertEqual(cp.match_rules("Acme", patterns), {"private-pattern-1"})

    def test_no_usable_patterns_is_an_error(self) -> None:
        for text in ("", " \n", "# only a comment"):
            with self.subTest(text), self.assertRaises(cp.ConfigError):
                self.load(text)

    def test_a_bad_pattern_is_an_error_that_does_not_quote_it(self) -> None:
        for bad in ("(?P=zebracorp)", "z{99999999999999999999}"):
            with self.subTest(bad), self.assertRaises(cp.ConfigError) as caught:
                self.load(f"fine\n{bad}")
            self.assertEqual(str(caught.exception), "pattern 2 is not a valid regex")

    def test_a_name_is_found_across_uneven_spacing_and_line_breaks(self) -> None:
        patterns = self.load("acme corp")
        for marker in ("", "# ", "> ", "// ", "-- "):
            with self.subTest(marker):
                source = cp.text_source("x", f"{marker}We met Acme\n{marker}Corp there")
                self.assertEqual(cp.scan(source, patterns), [(2, "private-pattern-1")])
        source = cp.text_source("x", "fine\nAcme \u00a0Corp\nfine")
        self.assertEqual(cp.scan(source, patterns), [(2, "private-pattern-1")])

    def test_an_anchored_pattern_matches_a_line_with_a_windows_ending(self) -> None:
        source = cp.text_source("x", "fine\r\nacme\r\n")
        self.assertEqual(cp.scan(source, self.load("^acme$")), [(2, "private-pattern-1")])


class Branch(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.repo = Path(folder.name)
        environ = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}
        for role in ("AUTHOR", "COMMITTER"):
            environ |= {f"GIT_{role}_NAME": "test", f"GIT_{role}_EMAIL": "test@example.com"}
        environ[cp.PATTERNS_ENV] = "acme"
        patcher = mock.patch.dict(os.environ, environ)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.git("init", "-q", "-b", "main")
        self.commit({"old.md": f"already here {INTERNAL_IP}\nsecond\n"})
        self.git("switch", "-q", "-c", "work")

    def git(self, *args: str) -> None:
        subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True)

    def commit(self, files: dict[str, str | None], message: str = "docs: change") -> None:
        for name, text in files.items():
            path = self.repo / name
            if text is None:
                path.unlink()
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(text.encode())
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)

    def check(self, *args: str) -> tuple[int, list[str]]:
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            code = cp.main(["--root", str(self.repo), "--base", "main", *args])
        return code, [line for line in output.getvalue().splitlines() if line.startswith("- ")]

    def test_only_added_lines_count_and_the_match_is_not_printed(self) -> None:
        self.commit({"old.md": f"already here {INTERNAL_IP}\nsecond\nthird {INTERNAL_IP}\n"})
        code, [finding] = self.check()
        self.assertEqual(code, 1)
        self.assertRegex(finding, r"^- commit \w+, old\.md, line 3: internal-ipv4$")

    def test_clean_changes_removals_and_renames_pass(self) -> None:
        self.git("mv", "old.md", "new.md")
        self.git("commit", "-q", "-m", "docs: rename")
        self.commit({"new.md": None, "page.md": "fine\n"})
        self.assertEqual(self.check(), (0, []))

    def test_a_line_added_and_removed_again_is_found(self) -> None:
        self.commit({"page.md": "Acme\n"})
        self.commit({"page.md": "fine\n"})
        code, findings = self.check()
        self.assertEqual((code, len(findings)), (1, 1))

    def test_a_merge_counts_only_for_what_it_adds_itself(self) -> None:
        self.commit({"page.md": "fine\n"})
        self.git("switch", "-q", "main")
        self.commit({"other.md": "Acme on main\n"})
        self.git("switch", "-q", "work")
        self.git("merge", "-q", "--no-ff", "-m", "chore: merge main", "main")
        self.assertEqual(self.check(), (0, []))
        self.git("switch", "-q", "main")
        self.commit({"third.md": "fine\n"})
        self.git("switch", "-q", "work")
        self.git("merge", "-q", "--no-ff", "--no-commit", "main")
        self.commit({"page.md": "fine\nAcme\n"}, "chore: merge main again")
        code, [finding] = self.check()
        self.assertEqual(code, 1)
        self.assertIn(", page.md, line 2: private-pattern-1", finding)

    def test_the_configs_that_need_internal_addresses_may_hold_them(self) -> None:
        address = f"href: http://{INTERNAL_IP}\n"
        private = f"{PUBLIC_IP} {MAC} {IPV6}"
        self.commit({"stacks/homepage/config/services.yaml": address, "kubernetes/a.yaml": address})
        self.assertEqual(self.check(), (0, []))
        self.commit(
            {
                "stacks/homepage/config/bookmarks.yaml": f"Acme {EMAIL}\n{private}\n",
                "stacks/homepage/docker-compose.yaml": address,
            }
        )
        rules = [finding.rsplit(": ", 1)[1] for finding in self.check()[1]]
        self.assertEqual(
            sorted(rules),
            [
                "email-address",
                "internal-ipv4",
                "ipv6-address",
                "mac-address",
                "private-pattern-1",
                "public-ipv4",
            ],
        )

    def test_a_file_name_that_matches_is_found_but_not_printed(self) -> None:
        os.environ[cp.PATTERNS_ENV] = "acme corp"
        names = ("acme  corp.md", "acme corp.png", "acme corp and sons.bin")
        self.commit({names[0]: f"{EMAIL}\n", names[1]: "\0", names[2]: "\0"})
        code, findings = self.check()
        self.assertEqual((code, len(findings)), (1, 5))
        self.assertNotRegex(" ".join(findings), "acme|corp|sons")

    def test_a_rename_to_a_matching_name_is_found(self) -> None:
        self.git("mv", "old.md", "acme.md")
        self.git("commit", "-q", "-m", "docs: rename")
        self.assertRegex(self.check()[1][0], r"^- file names of commit \w+, line 1: private")

    def test_a_file_with_a_matching_name_can_be_renamed_or_removed(self) -> None:
        self.git("switch", "-q", "main")
        self.commit({"acme.md": "one\ntwo\n", "acme.txt": "three\nfour\n", "a and b.bin": "\0"})
        self.git("branch", "-f", "work")
        self.git("switch", "-q", "work")
        self.git("mv", "acme.md", "page.md")
        self.commit({"acme.txt": None, "a and b.bin": None})
        self.assertEqual(self.check(), (0, []))

    def test_a_name_with_a_space_keeps_its_path(self) -> None:
        self.commit({"Media Server.json": "Acme\n"})
        self.assertIn(", Media Server.json, line 1:", self.check()[1][0])

    def test_added_lines_that_look_like_diff_syntax_are_read(self) -> None:
        text = "++ b/x Acme\n@@ -1 +1 @@ Acme\ndiff --git Acme\nfine\u2028Acme\n"
        self.commit({"page.md": text})
        self.assertEqual(len(self.check()[1]), 4)

    def test_a_binary_file_other_than_an_image_is_a_finding(self) -> None:
        self.commit({"assets/shot.png": "\0"})
        self.assertEqual(self.check(), (0, []))
        self.commit(
            {
                "page.md": "Acme\0\n",
                "shot.png.bin": "\0",
                "hidden.txt": "Acme\n",
                ".gitattributes": "*.txt -diff\n",
            }
        )
        findings = self.check()[1]
        self.assertEqual(len(findings), 3)
        self.assertRegex(findings[0], r"^- commit \w+, a binary file, line 1: binary-file$")

    def test_commit_emails_and_messages_are_read(self) -> None:
        for role in ("AUTHOR", "COMMITTER"):
            with mock.patch.dict(os.environ, {f"GIT_{role}_EMAIL": EMAIL}):
                self.commit({f"{role}.md": "fine\n"})
        self.commit({"page.md": "fine\n"}, "docs: note\n\nFor Acme")
        findings = [finding.split(" commit ")[0] for finding in self.check()[1]]
        self.assertEqual(findings, ["- author and committer of"] * 2 + ["- message of"])

    def write_event(self, **fields: object) -> str:
        event = Path(self.repo, ".git", "event.json")
        pull_request = {"title": "fine", "body": None, "head": {"ref": "docs/fine"}}
        event.write_text(json.dumps({"pull_request": pull_request | fields}))
        return str(event)

    def test_the_script_fails_a_pull_request_on_its_text(self) -> None:
        self.commit({"page.md": "fine\n"})
        cases: tuple[tuple[str, dict[str, object]], ...] = (
            ("pull request title", {"title": "for Acme"}),
            ("pull request body", {"body": "for Acme"}),
            ("branch name", {"head": {"ref": "docs/acme"}}),
        )
        for label, fields in cases:
            script = [sys.executable, "-I", "-S", cp.__file__, "--base", "main"]
            script += ["--event", self.write_event(**fields)]
            with self.subTest(label):
                done = subprocess.run(script, cwd=self.repo, capture_output=True, text=True)
                self.assertEqual(done.returncode, 1, done.stderr)
                self.assertIn(f"- {label}, line 1: private-pattern-1\n", done.stdout)

    def test_a_check_that_cannot_run_never_passes(self) -> None:
        self.assertEqual(self.check("--event", self.write_event())[0], 2, "no commits")
        self.commit({"page.md": "Acme\n"})
        self.assertEqual(self.check("--base", "nosuchref")[0], 2)
        os.environ[cp.PATTERNS_ENV] = ""
        self.assertEqual(self.check()[0], 2)
        patterns = Path(self.repo, ".git", "patterns.txt")
        self.assertEqual(self.check("--patterns-file", str(patterns))[0], 2)
        patterns.write_text("acme\n")
        self.assertEqual(self.check("--patterns-file", str(patterns))[0], 1)

    def test_the_default_base_is_main_on_origin(self) -> None:
        self.git("update-ref", "refs/remotes/origin/main", "main")
        self.commit({"page.md": "Acme\n"})
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cp.main(["--root", str(self.repo)]), 1)


if __name__ == "__main__":
    unittest.main()
