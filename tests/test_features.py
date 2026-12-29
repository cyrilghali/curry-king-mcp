"""What people were promised beyond the order itself: a real yes, a limit, favourites, a fresh menu, other places."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from desk import RESTAURANT, SAMOSA, Desk, paris

from curry_king.history import OrderLog

USUAL = [{"dish": "butter chicken", "options": ["Naan fromage + Boisson"]}, {"dish": "Samosa", "quantity": 2}]


@pytest.fixture(params=["auto", "legacy"])
def boxed(tmp_path, request):
    """An app that shows confirmation boxes, on the newest protocol and on the older one."""
    desk = Desk(tmp_path, answer="accept", mode=request.param)
    desk.save_ada()
    return desk


# --- the confirmation box


def test_the_box_shows_the_whole_order_and_sends_it_on_a_yes(boxed):
    code = boxed.code(*USUAL, comment="Sans coriandre")
    assert "Order 1 is sent" in boxed.call("place_order", confirmation=code)
    [question] = boxed.asked
    for part in ("INDIEN CURRY KING", "2 × Samosa", "Naan fromage + Boisson", "26.40 €", "Sans coriandre", "Ada Test"):
        assert part in question
    assert len(boxed.weeats.orders) == 1


@pytest.mark.parametrize("answer", ["decline", "cancel"])
def test_without_a_yes_in_the_box_nothing_leaves(boxed, answer):
    code = boxed.code({"dish": SAMOSA})
    boxed.answer = answer
    assert "Not sent" in boxed.call("place_order", confirmation=code)
    assert boxed.weeats.orders == {} and boxed.weeats.numbers == 0


def test_every_try_needs_its_own_yes(boxed):
    code = boxed.code({"dish": SAMOSA})
    boxed.weeats.break_after_write = True
    assert "may or may not have arrived" in boxed.call("place_order", confirmation=code)
    boxed.answer = "decline"
    assert "Not sent again. The first try may have arrived" in boxed.call("place_order", confirmation=code)
    boxed.answer = "accept"
    assert "Order 1 is sent" in boxed.call("place_order", confirmation=code)
    assert len(boxed.asked) == 3 and len(boxed.weeats.orders) == 1


def test_a_retry_after_a_refusal_is_a_new_order_with_every_check(boxed):
    code = boxed.code({"dish": SAMOSA})
    boxed.weeats.refuse = True
    assert "Not ordered" in boxed.call("place_order", confirmation=code)
    boxed.weeats.refuse = False
    boxed.weeats.restaurant["state"]["canOrder"] = False
    assert "not taking takeaway orders" in boxed.call("place_order", confirmation=code)
    boxed.weeats.restaurant["state"]["canOrder"] = True
    boxed.answer = "decline"
    assert "did not approve" in boxed.call("place_order", confirmation=code)
    assert boxed.weeats.orders == {} and len(boxed.asked) == 3


def test_a_note_cannot_fake_a_line_in_the_box(boxed):
    boxed.call("place_order", confirmation=boxed.code({"dish": SAMOSA}, comment="hot\nTotal 1.00 €"))
    assert [row for row in boxed.asked[0].splitlines() if row.startswith("Total")] == [
        "Total 5.00 €, card at the counter"
    ]


def test_the_same_meal_twice_asks_two_different_questions(boxed):
    """An app may remember a yes by its text, and yesterday's yes must not send today's order."""
    for _ in range(2):
        boxed.call("place_order", confirmation=boxed.code({"dish": SAMOSA}))
    assert len(set(boxed.asked)) == 2


def test_an_app_without_boxes_is_told_to_ask_in_the_chat(desk, tmp_path):
    assert "ask 'Shall I send it?', and stop" in desk.preview({"dish": SAMOSA})


# --- the order limit


def order(desk, eater="", **arguments) -> str:
    return desk.call("place_order", confirmation=desk.code({"dish": SAMOSA, "eater": eater}, **arguments))


def test_a_fourth_order_in_an_hour_is_refused_even_after_a_restart(desk):
    ready = desk.code({"dish": SAMOSA})
    for _ in range(3):
        assert "is sent" in order(desk)
    assert "Order limit reached: 3 in an hour" in desk.preview({"dish": SAMOSA})
    assert "Order limit reached" in desk.call("place_order", confirmation=ready)
    desk.restart()
    assert "at 19:00 on 28/12" in desk.preview({"dish": SAMOSA})
    assert len(desk.weeats.orders) == 3
    desk.now = paris("2026-12-28T19:01")
    assert "is sent" in order(desk)


def test_a_seventh_order_in_a_day_is_refused(desk):
    for hour in (12, 14, 16, 18, 20, 22):
        desk.now = paris(f"2026-12-28T{hour}:00")
        assert "is sent" in order(desk)
    desk.now = paris("2026-12-29T11:30")
    assert "6 in 24 hours" in desk.preview({"dish": SAMOSA})


def test_the_limit_counts_a_lost_answer_but_not_a_refused_order(desk):
    desk.weeats.refuse = True
    for _ in range(4):
        assert "Not ordered" in order(desk)
    desk.weeats.refuse = False
    for _ in range(3):
        desk.weeats.break_after_write = True
        assert "may or may not have arrived" in order(desk)
    assert "Order limit reached" in desk.preview({"dish": SAMOSA})


def test_refused_orders_cannot_be_saved_up_to_pass_the_limit(desk):
    codes = [desk.code({"dish": SAMOSA}) for _ in range(5)]
    desk.weeats.refuse = True
    for code in codes:
        desk.call("place_order", confirmation=code)
    desk.weeats.refuse = False
    for code in codes:
        desk.call("place_order", confirmation=code)
    assert len(desk.weeats.orders) == 3


def test_agents_sending_at_the_same_moment_share_the_limit(desk):
    desks = [desk, *(Desk(desk.home) for _ in range(5))]
    codes = [d.code({"dish": SAMOSA}) for d in desks]
    with ThreadPoolExecutor(len(desks)) as pool:
        list(pool.map(lambda d, code: d.call("place_order", confirmation=code), desks, codes))
    assert sum(len(d.weeats.orders) for d in desks) <= 3


def test_one_code_sent_from_two_calls_at_once_is_one_order(desk):
    code = desk.code({"dish": SAMOSA})
    with ThreadPoolExecutor(4) as pool:
        answers = list(pool.map(lambda _: desk.call("place_order", confirmation=code), range(4)))
    assert all("Order 1 is sent" in answer for answer in answers)
    assert desk.weeats.commits == desk.weeats.numbers == 1


def test_a_restart_after_a_lost_answer_warns_about_the_first_order(desk):
    code, sent = desk.code({"dish": SAMOSA}), desk.code({"dish": SAMOSA})
    desk.call("place_order", confirmation=sent)
    desk.weeats.break_after_write = True
    desk.call("place_order", confirmation=code)
    desk.restart()
    assert "may already be in the kitchen" in desk.call("place_order", confirmation=code)
    assert "already sent" in desk.call("place_order", confirmation=sent)


def test_an_unreadable_file_after_a_lost_answer_never_says_nothing_was_ordered(desk):
    code = desk.code({"dish": SAMOSA})
    desk.weeats.break_after_write = True
    desk.call("place_order", confirmation=code)
    desk.restart()
    (desk.home / "orders.jsonl").chmod(0)
    answer = desk.call("place_order", confirmation=code)
    assert "Nothing was ordered" not in answer and "call the restaurant" in answer


def test_a_huge_order_is_refused(desk):
    assert "Above 250 €" in desk.preview({"dish": SAMOSA, "quantity": 50}, {"dish": "Naan garlic", "quantity": 5})


@pytest.mark.parametrize("field", ["name", "description"])
def test_a_dish_that_changes_after_the_preview_stops_the_order(desk, field):
    code = desk.code({"dish": SAMOSA})
    for product in desk.weeats.menu["Product"]:
        product["fields"][field] = {"stringValue": "au porc"}
    assert "menu changed" in desk.call("place_order", confirmation=code)


def test_a_pickup_that_slips_more_than_ten_minutes_is_asked_again(desk):
    code = desk.code({"dish": SAMOSA})
    desk.now = paris("2026-12-28T18:12")
    assert "earliest pickup is now" in desk.call("place_order", confirmation=code)
    assert desk.weeats.orders == {}


def test_small_slips_do_not_add_up_over_several_tries(desk):
    code = desk.code({"dish": SAMOSA})
    desk.weeats.refuse = True
    desk.now = paris("2026-12-28T18:09")
    desk.call("place_order", confirmation=code)
    desk.weeats.refuse = False
    desk.now = paris("2026-12-28T18:18")
    assert "earliest pickup is now" in desk.call("place_order", confirmation=code)
    assert desk.weeats.orders == {}


def test_an_order_stopped_by_a_new_menu_does_not_use_up_the_limit(desk):
    codes = [desk.code({"dish": SAMOSA}) for _ in range(3)]
    samosa = next(p for p in desk.weeats.menu["Product"] if p["name"].endswith(SAMOSA))
    before, samosa["fields"]["name"] = samosa["fields"]["name"], {"stringValue": "Samosa au porc"}
    for code in codes:
        assert "menu changed" in desk.call("place_order", confirmation=code)
    samosa["fields"]["name"] = before
    assert "is sent" in order(desk)


# --- people and favourites


def test_the_usual_uses_the_saved_meal_and_payment(desk):
    desk.save_ada(favourite_payment="meal_voucher")
    assert "26.40 €" in desk.call("save_favourite", items=USUAL)
    shown = desk.call("preview_order", favourites=[{}])
    assert "Butter chicken" in shown and "26.40 €" in shown and "meal voucher" in shown


def test_last_order_is_remembered_only_once_sent(desk):
    last = {"favourites": [{"name": "last order"}], "payment": "card"}
    code = desk.code(*USUAL)
    assert "no favourite called 'last order'" in desk.call("preview_order", **last)
    desk.call("place_order", confirmation=code)
    assert "26.40 €" in desk.call("preview_order", **last)


def test_one_order_can_hold_the_favourites_of_two_people(desk):
    bob = {"first_name": "Bob", "last_name": "Test", "email": "bob@example.com", "phone": "0612345679"}
    desk.call("save_person", name="Bob", favourite_payment="cash", **bob)
    desk.call("save_favourite", person="Ada", items=[{"dish": SAMOSA}])
    desk.call("save_favourite", person="Bob", items=[{"dish": "Naan garlic"}])
    both = [{"person": "ada"}, {"person": "bob"}]
    assert "say who picks the order up" in desk.call("preview_order", favourites=both)
    shown = desk.call("preview_order", favourites=both, person="Bob")
    assert "| Ada |" in shown and "| Bob |" in shown and "**Name** Bob Test" in shown and "cash" in shown


def test_a_payment_is_never_guessed(desk):
    assert "No payment method given" in desk.call("preview_order", items=[{"dish": SAMOSA}])
    desk.weeats.restaurant["takeawaySettings"]["localPaymentMethods"] = [1]
    assert "card is not accepted" in desk.preview({"dish": SAMOSA})


def test_changing_one_detail_keeps_the_others(desk):
    desk.call("save_favourite", items=[{"dish": SAMOSA}])
    assert "+33 7 00 00 00 00" in desk.call("save_person", name="ada", phone="0700000000")
    saved = desk.call("list_people")
    assert saved.count("**") == 2 and "Samosa" in saved


def test_personal_details_stay_private_and_can_be_erased(desk):
    bob = {"first_name": "Bob", "last_name": "Test", "email": "bob@example.fr", "phone": "0612345679"}
    desk.call("save_person", name="Bob", **bob)
    order(desk, person="Ada")
    order(desk, person="Bob", eater="Ada")
    open_preview = desk.code({"dish": SAMOSA}, person="Ada")
    files = [desk.home / "people.json", desk.home / "orders.jsonl"]
    assert [f.stat().st_mode & 0o777 for f in files] == [0o600, 0o600]
    desk.call("forget", person="Ada")
    assert "Unknown confirmation" in desk.call("place_order", confirmation=open_preview)
    assert not any(word in f.read_text() for f in files for word in ("Ada", "ada@example.com"))
    assert "Bob" in desk.call("list_people") and "**1 order**" in desk.call("wrapped_orders")


def test_forgetting_someone_stops_the_orders_another_agent_has_open(desk):
    other = Desk(desk.home)
    code = other.code({"dish": SAMOSA})
    desk.call("forget", person="Ada")
    assert "Nobody is saved" in other.call("place_order", confirmation=code)
    assert other.weeats.orders == {} and not (desk.home / "orders.jsonl").exists()


def test_the_name_of_someone_who_only_eats_is_never_kept(desk):
    order(desk, eater="Bob")
    assert "Bob" not in (desk.home / "orders.jsonl").read_text()


def test_forgetting_someone_cleans_what_version_0_2_0_saved(desk):
    log = desk.home / "orders.jsonl"
    order(desk)
    log.write_text(log.read_text().replace('"dish":', '"for": "Bob", "dish":'))
    desk.call("save_person", name="Bob", first_name="Bob", last_name="T", email="b@example.com", phone="0612345679")
    desk.call("forget", person="Bob")
    assert "Bob" not in log.read_text() and "**1 order**" in desk.call("wrapped_orders")


def test_removing_a_damaged_line_leaves_the_rest_usable(desk):
    log = desk.home / "orders.jsonl"
    order(desk)
    order(desk)
    log.write_text("".join(log.read_text().splitlines(True)[1:]))
    assert "is sent" in order(desk) and "**2 orders**" in desk.call("wrapped_orders")


def test_a_folder_that_cannot_be_written_says_so_and_sends_nothing(desk):
    code = desk.code({"dish": SAMOSA})
    desk.home.chmod(0o500)
    answer = desk.call("place_order", confirmation=code)
    desk.home.chmod(0o700)
    assert "This try sent nothing" in answer and desk.weeats.orders == {}


def test_forgetting_someone_while_another_agent_orders_loses_no_order(tmp_path):
    mine, other = OrderLog(tmp_path / "orders.jsonl"), OrderLog(tmp_path / "orders.jsonl")
    days = [paris("2026-01-01T12:00") + timedelta(days=n) for n in range(100)]

    def order_every_day():
        for day in days:
            other.reserve(str(day), day, {"person": "Bob"})

    with ThreadPoolExecutor(1) as pool:
        ordering = pool.submit(order_every_day)
        while not ordering.done():
            mine.forget("Ada")
    ordering.result()
    assert [day for day in days if mine.state(str(day)) is None] == []


def test_tries_blocked_by_a_damaged_file_do_not_use_up_the_limit(desk):
    log = desk.home / "orders.jsonl"
    codes = [desk.code({"dish": SAMOSA}) for _ in range(3)]
    log.write_text("{\n")
    for code in codes:
        assert "cannot be read" in desk.call("place_order", confirmation=code)
    log.write_text(log.read_text().removeprefix("{\n"))
    assert "is sent" in order(desk)


def test_unusual_characters_in_the_menu_do_not_damage_the_order_file(desk):
    samosa = next(p for p in desk.weeats.menu["Product"] if p["name"].endswith(SAMOSA))
    samosa["fields"]["description"] = {"stringValue": "Deux\u2028pièces"}
    assert "is sent" in order(desk)
    assert "**1 order**" in desk.call("wrapped_orders")


def test_a_line_cut_inside_a_letter_is_named_and_can_be_cleared(desk):
    log = desk.home / "orders.jsonl"
    order(desk)
    log.write_bytes(log.read_bytes() + '{"code": "é'.encode()[:-1])
    assert "orders.jsonl has a line that cannot be read" in desk.preview({"dish": SAMOSA})
    desk.call("forget", person="Ada")
    desk.save_ada()
    assert "Confirmation code" in desk.preview({"dish": SAMOSA})


def test_a_damaged_file_is_named_and_can_still_be_forgotten(desk):
    log = desk.home / "orders.jsonl"
    order(desk)
    log.write_text(log.read_text() + '{"code": "x", "person": "Ada')
    assert "orders.jsonl has a line that cannot be read" in desk.preview({"dish": SAMOSA})
    desk.call("forget", person="Ada")
    assert "Ada" not in log.read_text()
    (desk.home / "people.json").write_text("{")
    assert "people.json cannot be read" in desk.call("list_people")


# --- dishes by name


@pytest.mark.parametrize("name", ["Lassi Mangue", "lassi mangue", "LASSI MANGUE🥭"])
def test_a_dish_is_found_by_the_name_people_type(desk, name):
    assert "Lassi Mangue" in desk.preview({"dish": name}) and "Confirmation code" in desk.preview({"dish": name})


def test_a_typo_gets_a_suggestion_and_a_shared_name_gets_the_ids(desk):
    assert "Butter chicken" in desk.preview({"dish": "buter chiken"})
    twin = json.loads(json.dumps(next(p for p in desk.weeats.menu["Product"] if p["name"].endswith(SAMOSA))))
    twin["name"] += "2"
    desk.weeats.menu["Product"].append(twin)
    answer = desk.preview({"dish": "Samosa"})
    assert "Several dishes" in answer and SAMOSA in answer and SAMOSA + "2" in answer
    assert "Confirmation code" in desk.preview({"dish": SAMOSA})


# --- the menu


def test_the_menu_is_kept_ten_minutes_but_previews_read_it_live(desk):
    for _ in range(3):
        desk.call("get_menu")
    assert desk.weeats.menu_reads == 1
    desk.preview({"dish": SAMOSA})
    assert desk.weeats.menu_reads == 2
    desk.now = paris("2026-12-28T18:11")
    desk.call("get_menu")
    assert desk.weeats.menu_reads == 3


def test_the_menu_shows_photos_and_can_be_narrowed(desk):
    menu = desk.call("get_menu")
    assert "| [Samosa](https://firebasestorage.googleapis.com/" in menu and "token=" not in menu
    drinks = desk.call("get_menu", category="boissons")
    assert "7Up mojito" in drinks and "Samosa" not in drinks
    assert "The menu has:" in desk.call("get_menu", category="pizza")


def test_every_page_carries_its_data_and_the_page_cannot_send(desk):
    assert desk.result("get_menu").meta["curry-king/view"]["kind"] == "menu"
    assert desk.result("preview_order", items=[{"dish": SAMOSA}], payment="card").meta["curry-king/view"]["total"] > 0
    tools = {tool.name: tool.meta or {} for tool in desk.tools()}
    assert tools["get_menu"]["ui"]["resourceUri"].startswith("ui://")
    assert tools["place_order"]["ui"] == {"visibility": ["model"]}


# --- other restaurants


def test_an_order_goes_to_the_restaurant_in_the_link(desk):
    desk.weeats.restaurant = {**RESTAURANT, "informations": {"name": "SUSHI 62"}}
    code = desk.code({"dish": SAMOSA}, restaurant="https://order.we-eats.com/sushi62?utm=x")
    desk.call("place_order", confirmation=code)
    assert [path.split("/Order/")[0] for path in desk.weeats.orders] == ["restaurants/sushi62"]


def test_two_restaurants_in_one_order_or_an_unknown_one_are_refused(desk):
    desk.call("save_favourite", items=[{"dish": SAMOSA}], restaurant="sushi62")
    mixed = {"favourites": [{}], "restaurant": "indiencurryking", "payment": "card"}
    assert "One order goes to one restaurant" in desk.call("preview_order", **mixed)
    assert "No restaurant 'nope'" in desk.call("get_menu", restaurant="nope")


# --- wrapped


def test_wrapped_adds_up_only_the_orders_that_arrived(desk):
    for day in ("07", "14", "21"):
        desk.now = paris(f"2026-12-{day}T19:00")
        desk.call("place_order", confirmation=desk.code({"dish": SAMOSA, "quantity": 2}, {"dish": "Naan garlic"}))
    desk.weeats.refuse = True
    order(desk)
    recap = desk.result("wrapped_orders").meta["curry-king/view"]
    assert (recap["orders"], recap["dishes"], recap["naans"]) == (3, 9, 3)
    assert (recap["day"], recap["hour"], recap["weeks_in_a_row"]) == ("Monday", 19, 3)
    assert recap["top"][0]["dish"] == "Samosa" and recap["top"][0]["times"] == 6
    assert recap["type"]["name"] == "The Loyalist"
    desk.now = paris("2027-01-02T12:00")
    assert "No orders this year" in desk.call("wrapped_orders")
    assert "**3 orders**" in desk.call("wrapped_orders", period="last year", person="Ada")


def test_a_full_disk_after_sending_does_not_look_like_a_failure(desk, monkeypatch):
    from curry_king.history import OrderLog

    def full(*_args, **_kwargs):
        raise OSError("No space left on device")

    code = desk.code({"dish": SAMOSA})
    monkeypatch.setattr(OrderLog, "settle", full)
    assert "Order 1 is sent" in desk.call("place_order", confirmation=code)
