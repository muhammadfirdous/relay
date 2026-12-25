"""Post-launch probes operate only on the selected debug app and checked controls."""

import asyncio
from unittest.mock import AsyncMock, Mock
from xml.etree import ElementTree as ET

import pytest

from relay import emulator
from relay import interaction as ui

DEVICE = {
    "name": "Demo_Pixel",
    "transport": "15",
    "api": "36",
    "serial": "emulator-5554",
}
APP = "org.example.demo"
FOCUS = f"  mCurrentFocus=Window{{abc u0 {APP}/.MainActivity}}"
XML = "app/src/main/res/values/strings.xml"


def step(action="text", target="result", value=""):
    return {"action": action, "id": target, "value": value}


@pytest.mark.parametrize(
    "bad",
    [
        [],
        [step()] * 17,
        [step("tap")],
        [step("launch"), step()],
        [step("visible", value="quit")],
        [step(target="../test")],
        [step("enter", value="abc;def"), step()],
        [step("enter", value="hello\nworld"), step()],
        [step("enter", value="x" * 65), step()],
        [step("text", value="x" * 513)],
        [step("text", value="@string/../no")],
        [dict(step(), x="50")],
    ],
)
def test_rejects_unbounded_or_incomplete_steps(bad):
    with pytest.raises(ValueError):
        ui.validate(bad)


def test_uses_applied_label_and_literal_results():
    plan = [
        step("text", "button", "@string/label"),
        step("tap", "button"),
        step(value="Expected\nOutput"),
    ]
    for label in ("Calculate", "Calculate results"):
        resolved = ui.resolve(
            plan,
            {
                XML: f'<resources><string name="label">{label}</string></resources>'.encode()
            },
        )
        assert (
            resolved[0]["value"] == label
            and resolved[-1]["value"] == "Expected\nOutput"
        )
    assert plan[0]["value"] == "@string/label"
    for raw in [
        b"<resources/>",
        b"<!DOCTYPE x><resources/>",
        b'<resources><string name="label"><b>text</b></string></resources>',
    ]:
        with pytest.raises(ValueError):
            ui.resolve(plan, {XML: raw})


def screen(target="result", app=APP, duplicate=False, **attrs):
    root = ET.Element("hierarchy")
    frame = ET.SubElement(root, "node", {"package": app, "bounds": "[0,0][800,900]"})
    for _ in range(2 if duplicate else 1):
        ET.SubElement(
            frame,
            "node",
            {
                "resource-id": f"{app}:id/{target}",
                "package": app,
                "enabled": "true",
                "bounds": "[10,100][100,300]",
                "clickable": "true",
                "password": "false",
                "text": "",
                "focused": "false",
                "class": "android.widget.EditText",
                **attrs,
            },
        )
    return ET.tostring(root, encoding="unicode") + "UI hierchary dumped to: /dev/tty"


@pytest.fixture
def session(monkeypatch):
    monkeypatch.setattr(emulator, "select", AsyncMock(return_value=DEVICE))
    monkeypatch.setattr(ui.asyncio, "sleep", AsyncMock())
    device = emulator.Session(DEVICE, "")
    device.call = AsyncMock()
    return device


def inputs(session):
    return [
        c.args[2:]
        for c in session.call.await_args_list
        if c.args[:2] == ("shell", "input")
    ]


@pytest.mark.parametrize(
    "page",
    [
        screen(app="other.app"),
        screen(duplicate=True),
        screen(password="true"),
        screen(enabled="false"),
        screen(clickable="false"),
        screen(bounds="[0,0][0,0]"),
        screen(bounds="[100,0][5000,200]"),
        "broken",
        "<!DOCTYPE hierarchy><hierarchy></hierarchy>",
    ],
)
def test_never_taps_if_unavailable(session, page):
    session.call.side_effect = [page, FOCUS]
    with pytest.raises(ValueError):
        asyncio.run(ui.perform(session, APP, step("tap")))
    assert inputs(session) == []


def test_focus_lost_or_prefilled_field_never_types(session):
    for results in [
        [screen(), FOCUS.replace(APP, "other.app")],
        [screen(text="existing field"), FOCUS],
        [screen(), FOCUS, "", screen(focused="false"), FOCUS],
        [screen(), FOCUS, "", screen(focused="true", password="true"), FOCUS],
        [screen(), FOCUS, "", screen(focused="true"), FOCUS.replace(APP, "android")],
    ]:
        session.call.reset_mock()
        session.call.side_effect = results
        with pytest.raises(ValueError):
            asyncio.run(ui.perform(session, APP, step("enter", value="4.5")))
        assert all(x[0] != "text" for x in inputs(session))


def test_typing_hides_only_open_keyboard_and_verifies_text(session):
    session.call.side_effect = [
        screen(text="Width", hint="Width"),
        FOCUS,
        "",
        screen(focused="true"),
        FOCUS,
        "",
        "mInputShown=true",
        FOCUS,
        "",
        screen(text="Test 4.5"),
        FOCUS,
    ]
    asyncio.run(ui.perform(session, APP, step("enter", value="Test 4.5")))
    assert inputs(session) == [
        ("tap", "55", "200"),
        ("text", "Test%s4.5"),
        ("keyevent", "KEYCODE_BACK"),
    ]


def test_wrong_result_stops_and_does_not_record_screen_contents(session):
    private = "OTHER FORM CONTENTS"
    session.call.side_effect = [
        screen(),
        FOCUS,
        "",
        *([screen(text=private), FOCUS] * 3),
    ]
    progress = Mock()
    with pytest.raises(ValueError, match="Step 2 failed") as failed:
        asyncio.run(
            ui.run(
                session,
                APP,
                [step("tap"), step(value="27"), step("visible")],
                {},
                progress,
            )
        )
    report = progress.call_args_list[0].kwargs["interaction"]
    assert report["status"] == "failed" and report["passed"] == 1
    assert [s["status"] for s in report["steps"]] == ["passed", "failed"]
    assert private not in str(report) + str(failed.value)
    assert inputs(session) == [("tap", "55", "200")]


def test_waits_for_expected_display_without_repeating_tap(session):
    session.call.side_effect = [
        screen(),
        FOCUS,
        "",
        screen(text="Pending"),
        FOCUS,
        screen(text="Expected\nOutput"),
        FOCUS,
        FOCUS,
    ]
    progress = Mock()
    asyncio.run(
        ui.run(
            session, APP, [step("tap"), step(value="Expected\nOutput")], {}, progress
        )
    )
    report = progress.call_args_list[0].kwargs["interaction"]
    assert report["status"] == "passed" and report["passed"] == 2
    assert inputs(session) == [("tap", "55", "200")]


def test_changed_emulator_blocks_actions(session, monkeypatch):
    monkeypatch.setattr(
        emulator, "select", AsyncMock(return_value={**DEVICE, "transport": "16"})
    )
    with pytest.raises(ValueError, match="connection changed"):
        asyncio.run(ui.run(session, APP, [step("tap"), step("visible")], {}, Mock()))
    session.call.assert_not_called()
