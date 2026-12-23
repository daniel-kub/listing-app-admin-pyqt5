from __future__ import annotations

from decimal import Decimal

import pytest

from listing_admin.core.catalog import BooleanDefinition, Catalog, CatalogFilter, Category, FilterKind, parse_definition
from listing_admin.core.catalog_changes import (
    CatalogChangeRunner, CategoryFormModel, FilterFormModel, Outcome, PendingChange, delete_filter, set_category_filters,
    update_filter,
)
from support import Call, Reply, category_json, coded, filter_json, ok, signed_in_app

FILTERS = "/api/admin/filters"
IN_USE = coded(409, "FILTER_IN_USE", "Potwierdź.", listing_count=3)
STAN = CatalogFilter.parse(filter_json())


@pytest.mark.parametrize("change", [
    set_category_filters(1, []), update_filter(5, None, BooleanDefinition()), delete_filter(STAN),
], ids=lambda change: change.method)
async def test_filter_in_use_is_repeated_with_force_only_after_confirmation(change):
    def handle(call: Call) -> Reply:
        if call.query.get("force") != "true":
            return IN_USE
        if call.method == "DELETE":
            return Reply(204)
        return ok(category_json() if "categories" in call.path else filter_json())

    app, server = await signed_in_app(handle)
    runner = CatalogChangeRunner(app)
    assert await runner.submit(change) is Outcome.NEEDS_CONFIRMATION
    assert runner.pending.message == "3 ogłoszenia stracą wartość filtra. Tego nie da się cofnąć."
    assert app.revision == 0
    assert await runner.submit(change) is Outcome.IGNORED

    assert await runner.confirm() is Outcome.DONE
    first, second = server.find(change.method, change.path)
    assert [first.query, second.query] == [{}, {"force": "true"}]
    assert first.body == second.body
    assert runner.pending is None and app.revision == 1


async def test_cancelling_sends_nothing():
    app, server = await signed_in_app(lambda _: IN_USE)
    runner = CatalogChangeRunner(app)
    await runner.submit(delete_filter(STAN))
    runner.cancel()
    assert await runner.confirm() is Outcome.IGNORED
    assert len(server.find("DELETE", f"{FILTERS}/5")) == 1
    assert app.revision == 0 and not app.toasts


def test_data_loss_message_forms():
    change = delete_filter(STAN)
    texts = [PendingChange(change, count).message.split(" wartość")[0] for count in (1, 2, 5, None)]
    assert texts == ["1 ogłoszenie straci", "2 ogłoszenia stracą", "5 ogłoszeń straci", "Część ogłoszeń straci"]


async def test_editing_a_filter_sends_only_what_changed():
    app, server = await signed_in_app(lambda _: ok(filter_json()))
    assert await FilterFormModel(app, STAN).submit()
    assert not server.find("PATCH", f"{FILTERS}/5")

    renamed = FilterFormModel(app, STAN)
    renamed.set_name(" Stan rzeczy ")
    assert await renamed.submit()
    reordered = FilterFormModel(app, STAN)
    reordered.move_option(reordered.options[1].id, -1)
    reordered.move_option(reordered.options[0].id, -1)
    assert await reordered.submit()
    assert [call.json for call in server.find("PATCH", f"{FILTERS}/5")] == [
        {"name": "Stan rzeczy"}, {"definition": {"type": "select", "options": ["używany", "nowy"]}},
    ]


async def test_range_accepts_a_decimal_comma_and_skips_empty_fields():
    app, server = await signed_in_app(lambda _: ok(filter_json(), 201))
    form = FilterFormModel(app)
    form.set_name("Waga")
    form.set_kind(FilterKind.RANGE)
    form.set_range(min=" 0,10 ", unit="kg")
    assert await form.submit()
    [call] = server.find("POST", FILTERS)
    assert call.json == {"name": "Waga", "definition": {"type": "range", "min": 0.1, "unit": "kg"}}
    assert b'"min": 0.10' in call.body  # a JSON number, exactly as typed


async def test_unchanged_range_is_not_sent():
    definition = {"type": "range", "min": Decimal("2.50"), "max": 10}
    app, server = await signed_in_app(lambda _: ok(filter_json()))
    form = FilterFormModel(app, CatalogFilter.parse(filter_json(definition=definition)))
    assert (form.min, form.max) == ("2,50", "10")
    form.set_range(min="2,5")
    assert await form.submit()
    assert len(server.calls) == 1


async def test_invalid_filter_sends_nothing():
    app, server = await signed_in_app(lambda _: ok(filter_json()))
    form = FilterFormModel(app)
    assert not await form.submit()
    assert form.name_error == "Nazwa musi mieć od 1 do 100 znaków."
    assert form.definition_error == "Dodaj co najmniej jedną opcję."
    form.set_name("Stan")
    form.add_option()
    first, second = (option.id for option in form.options)

    async def error_for(text: str, other: str = "") -> str | None:
        form.set_option(first, text)
        form.set_option(second, other)
        assert not await form.submit()
        return form.definition_error

    assert await error_for("a", " a ") == "Opcja „a” się powtarza."
    assert await error_for("b" * 101) == f"Opcja może mieć maks. 100 znaków: „{'b' * 30}…”."
    form.set_kind(FilterKind.RANGE)
    for low, high, message in [
        ("5", "1", "Minimum nie może być większe niż maksimum."),
        ("abc", "", "Minimum i maksimum muszą być liczbami, np. 10 albo 2,5."),
        ("1e5", "", "Minimum i maksimum muszą być liczbami, np. 10 albo 2,5."),
        ("", "٣", "Minimum i maksimum muszą być liczbami, np. 10 albo 2,5."),
    ]:
        form.set_range(min=low, max=high)
        assert not await form.submit()
        assert form.definition_error == message
    form.set_range(unit="u" * 21)
    assert not await form.submit()
    assert form.definition_error == "Jednostka może mieć maks. 20 znaków."
    assert not server.find("POST", FILTERS)


async def test_last_option_cannot_be_removed():
    app, _ = await signed_in_app(lambda _: Reply(204))
    form = FilterFormModel(app)
    form.remove_option(form.options[0].id)
    assert len(form.options) == 1


async def test_taken_name_is_shown_at_the_field():
    app, _ = await signed_in_app(
        lambda call: coded(409, "FILTER_EXISTS" if "filters" in call.path else "CATEGORY_EXISTS", "Zajęta")
    )
    category = CategoryFormModel(app)
    category.set_name("Książki")
    assert not await category.submit()
    assert (category.name_error, category.general_error) == ("Zajęta", None)
    item = FilterFormModel(app)
    item.set_name("Stan")
    item.set_kind(FilterKind.BOOLEAN)
    assert not await item.submit()
    assert item.name_error == "Zajęta"


async def test_new_subcategory_is_sent_with_its_parent_and_own_filters():
    app, server = await signed_in_app(lambda _: ok(category_json(2, parent_id=1), 201))
    parent = Category.parse(category_json(filter_ids=[5], inherited_filter_ids=[6]))
    form = CategoryFormModel(app, parent=parent)
    form.set_name("Rowery")
    assert form.inherited_filter_ids == {5, 6}
    form.set_filters(frozenset({9, 7}))
    assert await form.submit()
    [call] = server.find("POST", "/api/admin/categories")
    assert call.json == {"name": "Rowery", "parent_id": 1, "filter_ids": [7, 9]}


async def test_renaming_to_the_same_name_sends_nothing():
    app, server = await signed_in_app(lambda _: ok(category_json()))
    form = CategoryFormModel(app, editing=Category.parse(category_json()))
    form.set_name(" K1 ")
    assert await form.submit()
    assert len(server.calls) == 1


def test_blocked_actions_explain_why():
    full = Category.parse(category_json(listing_count=2))
    assert full.deletion_blocker == "Nie można usunąć: w tej kategorii są ogłoszenia (2 ogłoszenia)."
    assert full.subcategory_blocker == "Nie można dodać podkategorii: w tej kategorii są ogłoszenia (2 ogłoszenia)."
    parent = Category.parse(category_json(selectable=False))
    assert parent.deletion_blocker == "Nie można usunąć: najpierw usuń podkategorie."
    assert parent.subcategory_blocker is None
    assert Category.parse(category_json()).deletion_blocker is None


def test_tree_is_built_from_the_flat_list():
    categories = [
        category_json(3, parent_id=2), category_json(1), category_json(2, parent_id=1), category_json(9, parent_id=99),
    ]
    catalog = Catalog(tuple(map(Category.parse, categories)), ())
    assert [node.category.id for node in catalog.tree] == [1, 9]
    assert catalog.tree[0].children[0].children[0].category.id == 3
    assert catalog.path(3) == "K1 › K2 › K3" and catalog.path(404) == ""


def test_tree_survives_a_cycle():
    categories = [category_json(1, parent_id=2), category_json(2, parent_id=1), category_json(3, parent_id=3)]
    catalog = Catalog(tuple(map(Category.parse, categories)), ())
    assert catalog.path(1) == "K2 › K1"
    assert [node.category.id for node in catalog.tree] == [1, 3]


def test_filter_summaries():
    ranges = [{"min": 0, "max": 100, "unit": "km"}, {"min": 5}, {"max": 7}, {"unit": "kg"}, {}]
    assert [parse_definition({"type": "range", **item}).summary for item in ranges] == [
        "od 0 do 100 km", "od 5", "do 7", "kg", "",
    ]
    assert STAN.definition.summary == "nowy, używany"


async def test_somebody_elses_change_reloads_the_data():
    app, _ = await signed_in_app(lambda _: coded(404, "FILTER_NOT_FOUND", "Nie znaleziono filtra."))
    await CatalogChangeRunner(app).submit_or_notify(delete_filter(STAN))
    assert app.revision == 1 and [toast.text for toast in app.toasts] == ["Nie znaleziono filtra."]
