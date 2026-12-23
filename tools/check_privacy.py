"""Check what a branch adds for private details before it reaches this public repo.

Reads each commit in BASE..HEAD: its author and committer emails, its message, the names of the
files it adds or changes and the lines it adds. A merge counts only for the lines it adds itself.
Images are checked by name only, and any other binary file is a finding. Built-in rules cover
email, IPv4, IPv6 and MAC addresses and internal host names. Extra patterns come from
FORBIDDEN_PATTERNS (one regex per line) or from --patterns-file, so they stay out of the repo.

Findings show where the text is and which rule it matched, never the text itself, because the
logs of a public repo are public too.

Exit codes: 0 clean, 1 findings, 2 not checked (no patterns, a bad pattern, no commits or an error
from git).
"""

import argparse
import ipaddress
import json
import os
import re
import secrets
import subprocess
import sys
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import NamedTuple

PATTERNS_ENV = "FORBIDDEN_PATTERNS"

# These folders configure services by their internal address.
INTERNAL_ALLOWED = (
    "kubernetes/",
    "stacks/homepage/config/",
    "stacks/media-monitoring/prometheus/",
)
INTERNAL_RULES = frozenset({"internal-ipv4", "internal-name"})

EMAIL = re.compile(r"(?<![\w.%+-])[\w.%+-]+@((?:[a-z0-9-]+\.)+[a-z]{2,})", re.IGNORECASE)
SAFE_EMAIL_DOMAIN = re.compile(
    # A systemd unit such as getty@tty1.service has the form of an email address.
    r"(?:^|\.)(?:example\.(?:com|net|org)|example|invalid|test|service|slice|socket|timer)$"
    r"|^users\.noreply\.github\.com$",
    re.IGNORECASE,
)
SAFE_EMAILS = frozenset({"git@github.com", "noreply@github.com"})

IPV4 = re.compile(r"(?<![\d.])(\d{1,3}(?:\.\d{1,3}){3})(?:/(\d{1,2}))?(?!\d|\.\d)")
# An address can follow a label, as in nas:2001:db8::1, or end before a colon, as in ping output.
IPV6 = re.compile(
    r"(?:(?<![\w:.])|(?<=\w:))([0-9a-f:]{2,39})(?<![^:]:)(?:/(\d{1,3}))?(?!\w|:[\w:])", re.I
)
INTERNAL_NETWORKS = tuple(
    ipaddress.ip_network(network)
    for network in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10")
)
GLOBAL_IPV6 = ipaddress.ip_network("2000::/3")
LOCAL_IPV6 = tuple(ipaddress.ip_network(network) for network in ("fc00::/7", "fe80::/10"))
PUBLIC_RESOLVERS = frozenset(
    {
        *("1.1.1.1", "1.0.0.1", "8.8.8.8", "8.8.4.4", "9.9.9.9", "149.112.112.112"),
        *("94.140.14.14", "94.140.15.15"),
        *("2606:4700:4700::1111", "2606:4700:4700::1001"),
        *("2001:4860:4860::8888", "2001:4860:4860::8844", "2620:fe::fe"),
    }
)

MAC = re.compile(
    r"(?:(?<![\w:-])|(?<=\w{3}:))[0-9a-f]{2}([:-])(?:[0-9a-f]{2}\1){4}[0-9a-f]{2}(?![\w-]|:\w)",
    re.I,
)
SAFE_MAC = re.compile(r"(?:00[:-]){5}00|(?:ff[:-]){5}ff|aa[:-]bb[:-]cc[:-]dd[:-]ee[:-]ff", re.I)

INTERNAL_NAME = re.compile(
    r"(?<![\w.-])(?:\*\.)?(?:[a-z0-9_-]+\.)+(?:local|lan|internal|home\.arpa)(?![\w-]|\.\w)"
    r"|(?<![\w.-])(?!www\.)(?:\*\.)?(?:[a-z0-9_-]+\.)+andreaventi\.com(?![\w-]|\.\w)",
    re.IGNORECASE,
)
SAFE_NAME = re.compile(r"(?:^|\.)cluster\.local$|^host\.docker\.internal$", re.IGNORECASE)

READ_BY_NAME_ONLY = re.compile(r"(?:\.(?:gif|ico|jpe?g|png|webp)\"?| and /dev/null) differ$", re.I)
HUNK = re.compile(r"@@ -\S+ \+(\d+)")
LEADING_MARKER = re.compile(r"^(?:(?:#+|//+|>+|\*+|--)\s*)+")

Rules = list[tuple[str, re.Pattern[str]]]


class ConfigError(Exception):
    pass


class Line(NamedTuple):
    number: int
    text: str


class Source(NamedTuple):
    label: str
    lines: list[Line]
    internal_allowed: bool = False
    unread: bool = False


def load_patterns(environ: Mapping[str, str], patterns_file: Path | None) -> Rules:
    text = environ.get(PATTERNS_ENV, "")
    if not text.strip():
        if patterns_file is None or not patterns_file.is_file():
            raise ConfigError(f"no patterns: set {PATTERNS_ENV} or pass --patterns-file")
        text = patterns_file.read_text(encoding="utf-8")
    entries = [line.strip() for line in text.removeprefix("\ufeff").splitlines()]
    entries = [entry for entry in entries if entry and not entry.startswith("#")]
    if not entries:
        raise ConfigError("the pattern list is empty")
    rules: Rules = []
    for number, entry in enumerate(entries, start=1):
        try:
            rules.append((f"private-pattern-{number}", re.compile(entry, re.IGNORECASE)))
        except (re.error, OverflowError):
            # The error text can quote the pattern.
            raise ConfigError(f"pattern {number} is not a valid regex") from None
    return rules


def has_email(line: str) -> bool:
    return any(
        match[0].lower() not in SAFE_EMAILS and not SAFE_EMAIL_DOMAIN.search(match[1])
        for match in EMAIL.finditer(line)
    )


def is_network(address: str, prefix: str | None, longest: int) -> bool:
    if prefix is None or int(prefix) > longest:
        return False
    try:
        ipaddress.ip_network(f"{address}/{prefix}")
    except ValueError:
        return False
    return True


def addresses(
    pattern: re.Pattern[str], line: str, longest: int
) -> Iterator[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    for match in pattern.finditer(line):
        try:
            address = ipaddress.ip_address(match[1])
        except ValueError:
            continue
        if str(address) in PUBLIC_RESOLVERS or address.is_multicast:
            continue
        if not is_network(match[1], match[2], longest):
            yield address


def ipv4_rule(line: str) -> str | None:
    found = None
    for address in addresses(IPV4, line, 24):
        if address.is_global:
            return "public-ipv4"
        if any(address in network for network in INTERNAL_NETWORKS):
            found = "internal-ipv4"
    return found


def has_ipv6(line: str) -> bool:
    return any(
        (address in GLOBAL_IPV6 and address.is_global)
        or any(address in network for network in LOCAL_IPV6)
        for address in addresses(IPV6, line, 32)
    )


def has_mac(line: str) -> bool:
    return any(not SAFE_MAC.fullmatch(match[0]) for match in MAC.finditer(line))


def has_internal_name(line: str) -> bool:
    return any(not SAFE_NAME.search(match[0]) for match in INTERNAL_NAME.finditer(line))


def match_rules(text: str, patterns: Rules) -> set[str]:
    found = {name for name, pattern in patterns if pattern.search(text)}
    if rule := ipv4_rule(text):
        found.add(rule)
    for name, check in (
        ("email-address", has_email),
        ("ipv6-address", has_ipv6),
        ("mac-address", has_mac),
        ("internal-name", has_internal_name),
    ):
        if check(text):
            found.add(name)
    return found


def scan(source: Source, patterns: Rules) -> list[tuple[int, str]]:
    if source.unread:
        return [(1, "binary-file")]
    found: set[tuple[int, str]] = set()
    previous = ""
    for number, line in source.lines:
        text = line.rstrip("\r")
        for rule in match_rules(text, patterns):
            if not (source.internal_allowed and rule in INTERNAL_RULES):
                found.add((number, rule))
        # Search again with even spacing and the added line before it, because a name can wrap.
        flat = LEADING_MARKER.sub("", " ".join(text.split()))
        for name, pattern in patterns:
            if any(
                match.end() > len(previous) + 1 for match in pattern.finditer(f"{previous} {flat}")
            ):
                found.add((number, name))
        previous = flat
    return sorted(found)


def text_source(label: str, text: str) -> Source:
    # Git ends a line with "\n" only; splitlines() would also break inside a line.
    return Source(label, [Line(n, line) for n, line in enumerate(text.split("\n"), 1)])


def parse_diff(commit: str, diff: str, patterns: Rules) -> list[Source]:
    def label(name: str) -> str:
        # A matching name stays out of the log. The check of the file names reports it.
        shown = "a file whose name matches" if scan(text_source("", name), patterns) else name
        return f"commit {commit}, {shown}"

    sources: list[Source] = []
    source: Source | None = None
    number = 0
    for line in diff.split("\n"):
        if line.startswith("diff --git "):
            source = None
        elif source is None and line.startswith("+++ "):
            # Git ends a name that holds a space with a tab.
            path = line.removeprefix("+++ b/").rstrip("\t")
            source = Source(label(path), [], internal_allowed=path.startswith(INTERNAL_ALLOWED))
            sources.append(source)
        elif source is None and line.startswith("Binary files "):
            if not READ_BY_NAME_ONLY.search(line):
                sources.append(Source(f"commit {commit}, a binary file", [], unread=True))
        elif hunk := HUNK.match(line):
            number = int(hunk[1])
        elif source is not None and line.startswith("+"):
            source.lines.append(Line(number, line[1:]))
            number += 1
    return sources


def git_log(root: Path, commits: str, fmt: str, *options: str) -> Iterator[tuple[str, str]]:
    # A fresh marker separates the commits, so no file content can imitate one.
    marker = secrets.token_hex(16)
    command = ["git", "-c", "core.quotePath=false", "log", "-M", "--diff-merges=remerge"]
    command += [f"--format=%x00{marker}%h%n{fmt}", *options, commits]
    done = subprocess.run(command, cwd=root, check=True, capture_output=True)
    for record in done.stdout.decode("utf-8", "replace").split(f"\0{marker}")[1:]:
        commit, _, body = record.partition("\n")
        yield commit, body.strip("\n")


def commit_sources(root: Path, commits: str, patterns: Rules) -> Iterator[Source]:
    for commit, emails in git_log(root, commits, "%ae%n%ce", "--no-patch"):
        yield text_source(f"author and committer of commit {commit}", emails)
    for commit, message in git_log(root, commits, "%B", "--no-patch"):
        yield text_source(f"message of commit {commit}", message)
    for commit, names in git_log(root, commits, "", "--name-only", "--diff-filter=d"):
        yield text_source(f"file names of commit {commit}", names)
    options = ("--patch", "--unified=0", "--no-color", "--no-ext-diff", "--no-textconv")
    for commit, diff in git_log(root, commits, "", *options):
        yield from parse_diff(commit, diff, patterns)


def event_sources(event: Path) -> Iterator[Source]:
    pull_request = json.loads(event.read_text(encoding="utf-8"))["pull_request"]
    yield text_source("branch name", pull_request["head"]["ref"])
    for field in ("title", "body"):
        yield text_source(f"pull request {field}", pull_request[field] or "")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", default="origin/main", help="branch the changes merge into")
    parser.add_argument("--head", default="HEAD", help="last commit to check")
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="repository to check")
    parser.add_argument("--patterns-file", type=Path, help="file with one regex per line")
    parser.add_argument("--event", type=Path, help="GitHub event file with the pull request text")
    args = parser.parse_args(argv)

    try:
        patterns = load_patterns(os.environ, args.patterns_file)
        sources = list(commit_sources(args.root, f"{args.base}..{args.head}", patterns))
        if not sources:
            raise ConfigError(f"no commits between {args.base} and {args.head}")
        if args.event:
            sources += event_sources(args.event)
    except ConfigError as error:
        print(f"check_privacy: {error}", file=sys.stderr)
        return 2
    except subprocess.CalledProcessError as error:
        reason = error.stderr.decode("utf-8", "replace").strip()
        print(f"check_privacy: git failed: {reason}", file=sys.stderr)
        return 2

    findings = [
        f"- {source.label}, line {number}: {rule}"
        for source in sources
        for number, rule in scan(source, patterns)
    ]
    for finding in findings:
        print(finding)
    print(f"check_privacy: {len(sources)} texts checked, {len(findings)} findings")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
