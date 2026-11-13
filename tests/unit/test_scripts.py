"""Guards for the PowerShell scripts in infra/.

Windows PowerShell 5.1 reads a .ps1 file without a byte-order mark in the system
code page, so a character such as '·' prints as 'Â·' (seen in deploy-kb.ps1, 8 Nov).
Keeping the scripts plain ASCII avoids the problem on every machine.
"""
from pathlib import Path

import pytest

INFRA = Path(__file__).resolve().parents[2] / "infra"
SCRIPTS = sorted(INFRA.glob("*.ps1"))


@pytest.mark.parametrize("script", SCRIPTS, ids=lambda p: p.name)
def test_powershell_scripts_are_plain_ascii(script):
    for number, line in enumerate(script.read_text(encoding="utf-8").splitlines(), start=1):
        bad = [c for c in line if ord(c) > 127]
        assert not bad, f"{script.name} line {number} has non-ASCII {bad!r}"


def test_there_are_scripts_to_check():
    assert SCRIPTS


def test_comma_arguments_are_quoted():
    # PowerShell reads Name=isDefault,Values=true as an ARRAY and passes "System.Object[]" to
    # the AWS CLI ("The filter 'null' is invalid", deploy-app.ps1, 10 Nov). Quote such arguments.
    import re
    bare = re.compile(r"(?<![\"'\w])[A-Za-z]+=[^\s\"',]*,[^\s\"']*")
    offenders = []
    for script in SCRIPTS:
        for n, line in enumerate(script.read_text(encoding="utf-8").splitlines(), 1):
            code = re.sub(r"\"[^\"]*\"|'[^']*'", "", line.split("#", 1)[0])
            if bare.search(code):
                offenders.append(f"{script.name}:{n}: {line.strip()}")
    assert not offenders, "Quote comma-separated arguments:\n" + "\n".join(offenders)
