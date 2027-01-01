"""The verification-code email shows the code whole, on one line."""

import importlib
import os
import re
import sys
from unittest.mock import patch

import pytest

_TEST_DIR = os.path.dirname(os.path.abspath(__file__))
_SVC_DIR = os.path.normpath(os.path.join(_TEST_DIR, ".."))
_SERVICES_DIR = os.path.normpath(os.path.join(_SVC_DIR, ".."))
_COMMON_DIR = os.path.join(_SERVICES_DIR, "common")

for _p in [_SVC_DIR, _SERVICES_DIR, _COMMON_DIR]:
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)

email_service_module = importlib.import_module("email_service")

CODE = "048213"
# Narrowest phone screen we support, and how much a mail app may enlarge the text.
SCREEN_PX = 320
ENLARGED = 1.3
# A monospace digit is 0.6 em wide.
DIGIT_EM = 0.6


def _send(language):
    svc = email_service_module.email_service
    with patch.object(svc, "send_email", return_value=True) as mock_send:
        assert svc.send_verification_otp_email("user@example.com", CODE, language=language) is True
    args, _kwargs = mock_send.call_args
    return {"subject": args[1], "html": args[2], "text": args[3]}


def _rule(html, selector):
    body = re.search(re.escape(selector) + r"\s*\{([^}]*)\}", html)
    assert body, f"no {selector} rule"
    return dict(
        (name.strip(), value.strip())
        for name, value in (line.split(":", 1) for line in body.group(1).split(";") if ":" in line)
    )


def _px(value):
    return float(value.split()[0].removesuffix("px"))


@pytest.mark.parametrize("language", ["es", "en"])
class TestVerificationCodeEmail:
    def test_the_six_digits_are_together_and_never_wrap(self, language):
        html = _send(language)["html"]
        # the digits are one run of text, with the no-wrap rule on the element itself
        assert re.search(r'<div class="otp-code" style="white-space: nowrap;">' + CODE + "</div>", html)
        assert _rule(html, ".otp-code")["white-space"] == "nowrap"

    def test_the_code_fits_a_narrow_phone_even_enlarged(self, language):
        html = _send(language)["html"]
        code, box, content = _rule(html, ".otp-code"), _rule(html, ".otp-box"), _rule(html, ".content")
        side = _px(content["padding"].split()[-1]) + _px(box["padding"].split()[-1]) + _px(box["border"])
        room = SCREEN_PX - 2 * side
        width = len(CODE) * (DIGIT_EM * _px(code["font-size"]) + _px(code["letter-spacing"])) * ENLARGED
        assert width <= room, f"{width:.0f}px of code in {room:.0f}px"

    def test_the_code_is_also_in_the_subject_and_in_the_plain_text(self, language):
        mail = _send(language)
        assert mail["subject"].startswith(CODE + " ")
        assert CODE in mail["text"]
