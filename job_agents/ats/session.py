"""A persistent, per-user Chromium profile driving one application form."""

import re
import time
from pathlib import Path

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright

from job_agents.ats.scanner import Field, scan
from job_agents.ats.sites import CONFIRMATION, CONFIRMATION_URL

VIEWPORT = {"width": 1100, "height": 800}
CHALLENGES = (
    'iframe[src*="recaptcha"][src*="bframe"]',
    'iframe[src*="hcaptcha.com"]',
    'iframe[src*="challenges.cloudflare.com"]',
)
SECURITY_CODE = (
    'input[id*="security" i], input[name*="security_code" i], input[id*="verification" i]'
)


def digits(text: str) -> str:
    return re.sub(r"\D", "", text)


class ApplySession:
    def __init__(self, profile_dir: Path, headless: bool = True):
        profile_dir.mkdir(parents=True, exist_ok=True)
        # A killed pod leaves these behind. The queue's per-user lock guarantees sole ownership.
        for stale in profile_dir.glob("Singleton*"):
            stale.unlink(missing_ok=True)
        self.playwright = sync_playwright().start()
        try:
            self.context = self.playwright.chromium.launch_persistent_context(
                str(profile_dir), headless=headless, viewport=VIEWPORT
            )
        except Exception:
            self.playwright.stop()
            raise
        self.page = self.context.pages[0] if self.context.pages else self.context.new_page()
        self.page.set_default_timeout(15000)

    def close(self):
        try:
            self.context.close()
        finally:
            self.playwright.stop()

    def open(self, url: str):
        self.page.goto(url, wait_until="domcontentloaded")
        self.page.locator('input[type="email"], input[type="file"], input').first.wait_for(
            state="attached", timeout=30000
        )
        self.settle()
        self._decline_cookies()

    def _decline_cookies(self):
        banner = self.page.get_by_role(
            "button", name=re.compile(r"^\s*(deny|decline|reject)( all)?( cookies)?\s*$", re.I)
        )
        try:
            if banner.count() and banner.first.is_visible():
                banner.first.click(timeout=3000)
        except PlaywrightError:
            pass

    def settle(self, timeout=8000):
        try:
            self.page.wait_for_load_state("networkidle", timeout=timeout)
        except PlaywrightError:
            pass

    def fields(self) -> list[Field]:
        fields = scan(self.page)
        for item in fields:
            if item.kind == "combobox" and not item.options:
                item.options = [
                    {"label": label, "ap": ""} for label in self._combobox_options(item)
                ]
        return fields

    def control(self, ap: str):
        return self.page.locator(f'[data-ap="{ap}"]')

    def _visible_options(self):
        return self.page.locator('[role="option"]:visible, .dropdown-results > div:visible')

    def _combobox_options(self, item: Field) -> list[str]:
        """Options of a closed list. Search-as-you-type boxes show none until typed into."""
        box = self.control(item.ap)
        try:
            box.click()
            self.page.wait_for_timeout(250)
            options = self._visible_options()
            labels = options.all_inner_texts() if options.count() <= 60 else []
            box.press("Escape")
        except PlaywrightError:
            return []
        return [" ".join(t.split()) for t in labels if t.strip()]

    def upload_resume(self, path: Path) -> bool:
        files = [f for f in scan(self.page) if f.kind == "file"]
        preferred = [
            f
            for f in files
            if re.search(r"resume|\bcv\b", f"{f.element_id} {f.name} {f.label}", re.I)
        ]
        if not (preferred or files):
            return False
        self.control((preferred or files)[0].ap).set_input_files(str(path))
        # Some forms parse the resume and overwrite fields, so filling must wait for that.
        self.page.wait_for_timeout(2500)
        try:
            self.page.get_by_text(
                re.compile("analyzing resume|parsing your resume", re.I)
            ).wait_for(state="hidden", timeout=30000)
        except PlaywrightError:
            pass
        self.settle()
        return True

    def fill(self, item: Field, value):
        control = self.control(item.ap)
        if item.kind in {"text", "textarea"}:
            control.fill(str(value))
        elif item.kind == "select":
            control.select_option(label=str(value))
        elif item.kind == "radio":
            option = next(o for o in item.options if o["label"] == value)
            self.control(option["ap"]).check(force=True)
        elif item.kind == "checkboxes":
            for option in item.options:
                box = self.control(option["ap"])
                if (option["label"] in value) != box.is_checked():
                    box.set_checked(option["label"] in value, force=True)
        elif item.kind == "yesno":
            option = next(o for o in item.options if o["label"] == value)
            self.control(option["ap"]).click()
        elif item.kind == "combobox":
            self._choose(item, str(value))

    def _choose(self, item: Field, value: str):
        box = self.control(item.ap)
        box.click()
        box.fill("")
        box.press_sequentially(value[:60], delay=30)
        options = self._visible_options()
        try:
            options.first.wait_for(timeout=6000)
        except PlaywrightError:
            if not item.options:  # plain text field with optional suggestions
                box.press("Tab")
                return
            raise ValueError(f"No option matching '{value}' for {item.label}") from None
        texts = [" ".join(t.split()) for t in options.all_inner_texts()]
        exact = [i for i, t in enumerate(texts) if t.casefold() == value.casefold()]
        options.nth(exact[0] if exact else 0).click()

    def read(self, item: Field):
        control = self.control(item.ap)
        if item.kind in {"text", "textarea"}:
            return control.input_value()
        if item.kind == "select":
            return control.evaluate("el => el.options[el.selectedIndex].text.trim()")
        if item.kind in {"radio", "checkboxes"}:
            checked = [o["label"] for o in item.options if self.control(o["ap"]).is_checked()]
            return checked if item.kind == "checkboxes" else (checked[0] if checked else "")
        if item.kind == "yesno":
            for option in item.options:
                button = self.control(option["ap"])
                if button.evaluate(
                    "el => /active|selected/i.test(el.className) || "
                    "el.getAttribute('aria-pressed') === 'true'"
                ):
                    return option["label"]
            return ""
        return control.evaluate(
            """el => {
              const single = el.closest(
                '.select__control, [class*="combobox"], .application-field, div');
              const chosen = el.closest('.select__control')?.querySelector(
                '.select__single-value, .select__multi-value__label');
              return (chosen?.innerText || el.value || single?.innerText || '').trim();
            }"""
        )

    def matches(self, item: Field, value) -> bool:
        actual = self.read(item)
        if item.kind == "checkboxes":
            return sorted(actual) == sorted(value)
        expected, actual = " ".join(str(value).split()), " ".join(str(actual).split())
        if item.kind == "combobox":
            # Country pickers show only a dial code or a shortened place name once chosen.
            return bool(actual)
        if re.search(r"phone|mobile", item.label, re.I):
            return digits(actual).endswith(digits(expected)[-10:])
        return actual == expected

    def has_resume(self, filename: str) -> bool:
        attached = self.page.locator('input[type="file"]').evaluate_all(
            "els => els.flatMap(e => [...e.files].map(f => f.name))"
        )
        return filename in attached or self.page.get_by_text(filename).count() > 0

    def challenge(self) -> str | None:
        """A human check that is actually on screen (invisible badges do not count)."""
        for selector in CHALLENGES:
            for frame in self.page.locator(selector).all():
                try:
                    box = frame.bounding_box()
                    if frame.is_visible() and box and box["height"] > 150 and box["y"] > -100:
                        return "captcha"
                except PlaywrightError:
                    continue
        code = self.page.locator(SECURITY_CODE)
        if code.count() and code.first.is_visible():
            return "email_code"
        return None

    def confirmation(self) -> str | None:
        try:
            body = self.page.locator("body").inner_text(timeout=3000)
        except PlaywrightError:
            return None
        found = CONFIRMATION.search(body)
        if found:
            return " ".join(body[max(0, found.start() - 40) : found.end() + 160].split())
        if CONFIRMATION_URL.search(self.page.url):
            return self.page.url
        return None

    def form_errors(self) -> list[str]:
        errors = self.page.locator(
            '[role="alert"]:visible, .helper-text--error:visible, .error-message:visible, '
            '[class*="_error_"]:visible'
        ).all_inner_texts()
        return list(dict.fromkeys(" ".join(e.split()) for e in errors if e.strip()))[:8]

    def click_submit(self):
        button = self.page.get_by_role(
            "button", name=re.compile(r"^\s*submit( my)?( application)?\s*$", re.I)
        )
        if not button.count():
            button = self.page.locator('button[type="submit"], input[type="submit"]')
        button.last.click()

    def wait_for_outcome(self, seconds: float = 40):
        """Return the outcome ('submitted', 'challenge', 'errors' or 'unknown') and its detail."""
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self.page.wait_for_timeout(1000)
            if evidence := self.confirmation():
                return "submitted", evidence
            if kind := self.challenge():
                return "challenge", kind
            if errors := self.form_errors():
                return "errors", errors
        return "unknown", ""

    def screenshot(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.page.screenshot(path=str(path), full_page=True)

    def frame(self) -> bytes:
        return self.page.screenshot(type="jpeg", quality=55)

    def apply_input(self, event: dict):
        """Replay one action the user performed on the live view."""
        kind = event.get("type")
        if kind == "click":
            x = min(max(float(event["x"]), 0), 1) * VIEWPORT["width"]
            y = min(max(float(event["y"]), 0), 1) * VIEWPORT["height"]
            self.page.mouse.click(x, y)
        elif kind == "text":
            self.page.keyboard.type(str(event["text"])[:200], delay=60)
        elif kind == "key" and event.get("key") in {"Enter", "Tab", "Backspace", "Escape"}:
            self.page.keyboard.press(event["key"])
        elif kind == "scroll":
            self.page.mouse.wheel(0, max(-800, min(800, float(event["dy"]))))
