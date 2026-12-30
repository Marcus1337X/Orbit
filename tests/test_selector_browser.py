from conftest import exercise_page
from orbit.selector_rules import RULE


def test_selector_rule_ranking(kernel, tmp_path):
    async def exercise(page):
        await page.set_content("""
            <nav><button>Save</button><button>Save</button></nav>
            <main data-testid="editor">
              <button id="auto-1738240192837" name="primary" data-testid="save">Save</button>
              <button id="auto-1738240192838" name="secondary" data-testid="save">Save</button>
              <button id="auto-1738240192839" name="primary" data-testid="edit">Edit</button>
            </main>
            <div data-testid="dialog"><button>Confirm</button></div>
            <div><button>Confirm</button></div>
        """)

        async def generated(locator):
            rule = await page.locator(locator).evaluate(f"(el) => ({RULE}).call(el)")
            found = page.locator(rule)
            assert await found.count() == 1, rule
            assert await found.evaluate("(element, selector) => element === document.querySelector(selector)", locator)
            return rule

        rule = await generated("button#auto-1738240192837")
        assert rule == 'button[data-testid="save"][name="primary"]'
        await page.locator(rule).evaluate("""el => {
            el.id = 'auto-1987654321000';
            el.parentNode.append(el);
        }""")
        assert await page.locator(rule).get_attribute("id") == "auto-1987654321000"
        assert await generated("#auto-1987654321000") == rule
        assert await generated('[data-testid="dialog"] button') == 'div[data-testid="dialog"] > button'
        assert await generated("nav button:nth-of-type(2)") == "body > nav > button:nth-of-type(2)"

    exercise_page(kernel, tmp_path, exercise)
