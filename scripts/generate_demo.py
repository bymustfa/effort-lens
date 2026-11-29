"""Generate the synthetic Northwind POS demo and evaluation dataset.

    .venv/bin/python scripts/generate_demo.py [--out data/demo] [--seed 20261102]

Writes two JSONL files:

- tickets.jsonl: one TicketHistory per line.
- labels.jsonl:  one GoldLabel per line.

Every ticket comes from a scenario template. The effort band, gold CES,
category and business impact belong to the template and were chosen by
the person who wrote it. Nothing here runs EffortLens' scoring code or a
model, so the labels do not echo the scorer. Everything is fictional:
merchants, people, devices, addresses at example.com, phone numbers in
reserved or obviously fake ranges.

The output is deterministic for a given seed: running the script twice
yields identical bytes.
"""

from __future__ import annotations

import argparse
import random
import re
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from effortlens.core.models import (
    AuthorRole,
    BusinessImpact,
    Category,
    Comment,
    PreviousTicket,
    TicketHistory,
)
from effortlens.eval.dataset import Effort, GoldLabel

SEED = 20261102
BASE_DATE = datetime(2026, 11, 2, 7, 0, tzinfo=UTC)
# Tickets open over this many days after BASE_DATE.
SPREAD_DAYS = 20
DEFAULT_OUT = Path(__file__).resolve().parent.parent / "data" / "demo"
URL = "https://support.example.com/tickets/{id}"

C, A = AuthorRole.CUSTOMER, AuthorRole.AGENT
HW, BIL, ONB, SW, OTH = (
    Category.HARDWARE,
    Category.BILLING,
    Category.ONBOARDING,
    Category.SOFTWARE,
    Category.OTHER,
)
NONE, DEG, BLK = BusinessImpact.NONE, BusinessImpact.DEGRADED, BusinessImpact.BLOCKED


@dataclass(frozen=True)
class Beat:
    """One message in a scenario. One of `texts` is picked per ticket."""

    role: AuthorRole
    texts: tuple[str, ...]
    # Hours after the previous message, drawn uniformly.
    after: tuple[float, float] = (0.3, 3.0)
    channel: str | None = None
    # The ticket moved to another team just before this message.
    transfer: bool = False
    # The ticket was solved and this message opened it again.
    reopen: bool = False
    # Probability that this beat is part of a given ticket.
    p: float = 1.0
    # Add the usual greeting and sign-off around the text.
    wrap: bool = True


def c(*texts: str, **kw: object) -> Beat:
    return Beat(C, texts, **kw)  # type: ignore[arg-type]


def a(*texts: str, **kw: object) -> Beat:
    return Beat(A, texts, **kw)  # type: ignore[arg-type]


@dataclass(frozen=True)
class Scenario:
    slug: str
    effort: Effort
    gold_ces: tuple[int, ...]
    category: Category
    impact: BusinessImpact
    count: int
    subjects: tuple[str, ...]
    beats: tuple[Beat, ...]
    language: str = "en"
    hard_case: bool = False
    channels: tuple[str, ...] = ("email", "chat", "web")
    statuses: tuple[str, ...] = ("solved",)
    # Earlier tickets on the same topic: (min_days_before, max_days_before) each.
    repeats: tuple[tuple[int, int], ...] = ()
    # Chance of an unrelated earlier ticket from the same requester.
    noise_previous: float = 0.15
    greet: bool = True


# ---------------------------------------------------------------------------
# Scenario templates. Band, gold CES, category and impact are design choices.
# ---------------------------------------------------------------------------

EN_LOW: list[Scenario] = [
    Scenario(
        "receipt_logo",
        "low",
        (1, 1, 2),
        SW,
        NONE,
        9,
        (
            "Adding our logo to receipts",
            "Logo on printed receipts?",
            "How do I put my logo on the receipt",
        ),
        (
            c(
                "Is there a way to add our shop logo to the printed receipts? I couldn't find it "
                "in settings.",
                "Quick one: we just had our logo redone and I'd like it at the top of receipts. "
                "Where do I upload it?",
                "Can receipts show a logo? We'd like {merchant} branding on them.",
            ),
            a(
                "Yes! Go to Settings > Receipts > Branding and upload a PNG or JPG. Black and "
                "white works best on the P80. It prints from the next receipt on.",
                "You can upload it under Settings > Receipts > Header image. Keep it under 1 MB; "
                "thermal printers render it in black and white.",
                after=(0.3, 4),
            ),
            c(
                "Found it, looks great. Thanks!",
                "Perfect, that worked.",
                "Done, thank you for the quick answer.",
                after=(0.2, 6),
                p=0.6,
            ),
        ),
    ),
    Scenario(
        "invoice_copy",
        "low",
        (1, 1, 2),
        BIL,
        NONE,
        9,
        ("Copy of last month's invoice", "Need invoice {invoice} as PDF", "Invoice for October"),
        (
            c(
                "Our accountant needs a PDF copy of invoice {invoice}. Could you send it to "
                "{email}?",
                "I can't find October's invoice in the dashboard. Can you email it to me at "
                "{email}?",
                "Could I get a copy of our monthly subscription invoice? Bookkeeping asked for it.",
            ),
            a(
                "I've sent {invoice} to the address on file. Going forward you can download every "
                "invoice under Account > Billing > Invoices.",
                "Attached is the PDF. You'll also find all past invoices under Account > Billing.",
                after=(0.5, 6),
            ),
            c("Got it, thanks.", "Received, much appreciated.", after=(0.3, 8), p=0.5),
        ),
    ),
    Scenario(
        "payout_schedule",
        "low",
        (1, 1, 2),
        BIL,
        NONE,
        9,
        ("When do payouts arrive?", "Payout timing question", "How long until I get paid out"),
        (
            c(
                "We started taking cards on {weekday}. How long does it usually take for the "
                "money to reach our bank?",
                "Just wondering what the normal payout schedule is. Daily or weekly?",
                "First week using Northwind. When should I expect the first deposit?",
            ),
            a(
                "Standard payouts arrive two business days after the sale. The very first one can "
                "take up to five business days while we verify the bank account. Upcoming payouts "
                "are listed under Money > Payouts.",
                "Payouts are daily and land two business days after each sale. The first one may "
                "take a few extra days for verification.",
                after=(0.2, 5),
            ),
            c(
                "Great, that's what I needed to know.",
                "Makes sense, thanks!",
                after=(0.2, 4),
                p=0.4,
            ),
        ),
    ),
    Scenario(
        "add_staff",
        "low",
        (1, 1, 2),
        ONB,
        NONE,
        9,
        ("Adding a new employee", "How to create staff logins", "New cashier account"),
        (
            c(
                "We hired a new cashier, {staff}. How do I give her her own login with limited "
                "access?",
                "How do I add staff members so each person has their own PIN?",
                "Need to set up two new team members on the register. What's the best way?",
            ),
            a(
                "Head to Team > Members > Add member, enter their name and email and pick the "
                "Cashier role. They'll get a 4-digit PIN for the register.",
                "Under Team > Add member you can create them and choose a permission set. Cashier "
                "is a good fit for limited access: no refunds, no reports.",
                after=(0.2, 3),
            ),
            c("Done, she's in. Thanks!", "That worked, thank you.", after=(0.2, 5), p=0.5),
            a("Glad to hear it. Have a good shift!", after=(0.1, 2), p=0.3),
        ),
    ),
    Scenario(
        "paper_rolls",
        "low",
        (1, 1),
        HW,
        NONE,
        8,
        ("Which paper rolls for the P80?", "Receipt paper size", "Where to buy receipt rolls"),
        (
            c(
                "Running low on paper. What size rolls does the P80 printer take?",
                "Which thermal paper fits our receipt printer? The box got thrown out.",
                "Do you sell receipt paper or can I buy any brand?",
            ),
            a(
                "The P80 takes 80 mm wide thermal rolls up to 80 mm across; any brand works. You "
                "can also order them in the dashboard under Hardware > Supplies.",
                "80 mm thermal paper, any standard brand is fine. We sell boxes of 20 under "
                "Hardware > Supplies if that's easier.",
                after=(0.2, 4),
            ),
        ),
    ),
    Scenario(
        "tax_setup",
        "low",
        (1, 2, 2),
        ONB,
        NONE,
        8,
        ("Setting up sales tax", "Tax rate for takeaway items", "How do I add a second tax rate?"),
        (
            c(
                "We need two tax rates, one for eating in and one for takeaway. How do I set that "
                "up?",
                "How do I add sales tax to our items? Our rate is 8.25%.",
                "Can I have a different tax rate for alcohol and food?",
            ),
            a(
                "Go to Settings > Taxes, create each rate, then assign them to item categories. "
                "New items pick up the category's rate automatically.",
                "Settings > Taxes > Add rate. Once created, you can apply a rate to whole "
                "categories at once from the same screen.",
                after=(0.3, 4),
            ),
            c(
                "Thanks. Does the takeaway rate apply on its own when I mark an order as takeaway?",
                "And if an item is tax-exempt, do I just leave it unassigned?",
                "Great. Will this change past receipts?",
                after=(1, 5),
                p=0.8,
            ),
            a(
                "Yes, as long as the takeaway rate is set as the order-type rate.",
                "Exactly, unassigned items are sold without tax.",
                "No, only sales from now on.",
                after=(0.2, 3),
            ),
            c("Brilliant, all set.", "Thanks, sorted.", after=(0.2, 3), p=0.4),
        ),
    ),
    Scenario(
        "reader_firmware",
        "low",
        (1, 1, 2),
        HW,
        NONE,
        9,
        (
            "Reader asking for an update",
            "Firmware update prompt on Go reader",
            "Is the reader update safe?",
        ),
        (
            c(
                "The card reader is showing an update prompt. Is it okay to install it during "
                "opening hours?",
                "Got a message on the Go reader about new firmware. Do I need to do anything?",
                "Our reader wants to update. How long does it take?",
            ),
            a(
                "It's safe. The update takes about three minutes and the reader can't take "
                "payments meanwhile, so do it between customers or after closing.",
                "Nothing to worry about: install it when it's quiet, it takes a few minutes and "
                "the reader restarts by itself.",
                after=(0.2, 3),
            ),
            c("Ok, will do it tonight.", "Thanks, done.", after=(0.5, 10), p=0.5),
        ),
    ),
    Scenario(
        "export_report",
        "low",
        (1, 1, 2),
        SW,
        NONE,
        9,
        ("Exporting sales to CSV", "Download monthly sales report", "Report export for accountant"),
        (
            c(
                "How can I export last month's sales as a spreadsheet for my accountant?",
                "Is there a way to download item-level sales for October?",
                "My bookkeeper wants daily totals for the quarter. Can I get that out of the app?",
            ),
            a(
                "Reports > Sales, choose the date range, then Export > CSV. Tick 'Item details' "
                "if you need one row per item.",
                "On the web dashboard go to Reports, pick the range and click Export. Daily totals "
                "are under the Summary tab.",
                after=(0.2, 4),
            ),
            c("Exactly what I needed.", "Perfect, thanks.", after=(0.2, 5), p=0.5),
        ),
    ),
    Scenario(
        "change_bank",
        "low",
        (1, 2, 2),
        BIL,
        NONE,
        8,
        ("Changing payout bank account", "New bank account for deposits", "Update bank details"),
        (
            c(
                "We switched banks. How do I change where payouts go?",
                "Need to update the bank account our deposits go to. Where is that?",
                "How do I change our bank details for payouts?",
            ),
            a(
                "Money > Payout account > Edit. For security we confirm the change with the "
                "account owner and payouts pause for up to 24 hours while the new account is "
                "verified.",
                after=(0.3, 5),
            ),
            c(
                "Is there any way to skip the pause? We have a payout due tomorrow.",
                "Will I lose the payout that's due during the pause?",
                after=(0.3, 4),
                p=0.7,
            ),
            a(
                "Nothing is lost: if the new account isn't verified yet, tomorrow's payout simply "
                "goes to the old account.",
                after=(0.2, 3),
            ),
            c("Fair enough, thanks for explaining.", after=(0.2, 3), p=0.5),
        ),
    ),
    Scenario(
        "tipping",
        "low",
        (1, 1),
        SW,
        NONE,
        9,
        ("Turning on tips", "Tip screen on the reader", "Custom tip percentages"),
        (
            c(
                "Can we show a tip screen on the reader? Ideally 10, 15 and 20 percent.",
                "How do I turn on tipping? Customers keep asking.",
                "Is it possible to change the tip options to 5/10/15?",
            ),
            a(
                "Settings > Checkout > Tipping. Switch it on and enter up to three percentages; "
                "it shows on the reader right away.",
                after=(0.2, 3),
            ),
            c("Works, thanks!", after=(0.2, 3), p=0.4),
        ),
    ),
    Scenario(
        "holiday_hours",
        "low",
        (1, 1),
        OTH,
        NONE,
        8,
        (
            "Support hours over the holidays",
            "Are you open on Thanksgiving?",
            "Holiday support schedule",
        ),
        (
            c(
                "Will support be available over Thanksgiving weekend in case something breaks?",
                "Just checking: are you reachable on public holidays?",
                "What are your support hours around the end of the year?",
            ),
            a(
                "Yes, phone and chat support run around the clock, holidays included. Email "
                "replies may be a little slower.",
                after=(0.2, 6),
            ),
        ),
    ),
    Scenario(
        "discounts",
        "low",
        (1, 1, 2),
        SW,
        NONE,
        9,
        ("Creating a discount", "Staff discount button", "10% off for students"),
        (
            c(
                "How do I set up a 10% student discount that cashiers can apply at checkout?",
                "Can I make a staff discount that only managers can apply?",
                "Is there a way to set a discount that only runs on weekdays?",
            ),
            a(
                "Items > Discounts > Create. Choose percentage, give it a name and it appears on "
                "the checkout screen. You can limit it to roles or days in the same form.",
                after=(0.2, 4),
            ),
            c("Lovely, works.", "Thank you!", after=(0.2, 4), p=0.4),
        ),
    ),
    Scenario(
        "feature_request",
        "low",
        (1, 1),
        OTH,
        NONE,
        8,
        ("Suggestion: dark mode for the register", "Feature idea", "Would love split-bill by seat"),
        (
            c(
                "Not a problem, just an idea: a dark mode on the register app would be nice for "
                "our evening shifts.",
                "Feature request: splitting the bill by seat number would save us time on big "
                "tables. No rush at all.",
                "Small wish: could the end-of-day report also show the busiest hour?",
            ),
            a(
                "Thanks, that's a good one. I've passed it to our product team.",
                "Thanks for the idea! I've logged it with the product team.",
                after=(1, 20),
            ),
        ),
    ),
]

EN_HARD_LOW: list[Scenario] = [
    Scenario(
        "long_friendly_thread",
        "low",
        (2,),
        ONB,
        NONE,
        8,
        ("Getting set up before opening day", "A few setup questions", "New shop setup questions"),
        (
            c(
                "Hi there! We're opening {merchant} next month and I'm slowly setting everything "
                "up. Loving it so far. First question: can I import my item list from a "
                "spreadsheet?",
                "Hello! Setting up our new café and having fun with it. Can I bring my item list "
                "over from a spreadsheet?",
            ),
            a(
                "Congrats on the opening! Yes: Items > Import, then upload a CSV. There's a "
                "template on that page.",
                after=(0.05, 0.4),
            ),
            c(
                "Amazing, worked first try. Next silly question: can the register show item "
                "photos?",
                "Done, that was easy! Can I add photos to the item buttons?",
                after=(0.1, 0.5),
            ),
            a("Yes! Open an item and tap the image placeholder to add a photo.", after=(0.05, 0.3)),
            c(
                "Ha, perfect. And can the receipt say 'Thanks for visiting!' at the bottom?",
                "Lovely. Can I put a little thank-you note on the receipt?",
                after=(0.1, 0.6),
            ),
            a("Settings > Receipts > Footer text.", after=(0.05, 0.3)),
            c(
                "You're the best. Last one, I promise: can I see what sold best each day?",
                "Great. Last one: is there a report for best sellers?",
                after=(0.1, 0.6),
            ),
            a(
                "Reports > Items, sorted by quantity. You can pick any day there.",
                after=(0.05, 0.3),
            ),
            c(
                "That's everything. Thank you so much, easiest setup I've ever done!",
                "All sorted, thanks a million. You've been great!",
                after=(0.05, 0.5),
                p=0.8,
            ),
        ),
        channels=("chat",),
        noise_previous=0.0,
    ),
    Scenario(
        "furious_cosmetic",
        "low",
        (1, 2),
        SW,
        NONE,
        8,
        (
            "RECEIPT FONT IS RIDICULOUS",
            "Who approved this receipt layout??",
            "Unacceptable change to receipts",
        ),
        (
            c(
                "This is honestly unacceptable. Since your update the total on our receipts is in "
                "a slightly smaller font and it looks CHEAP. Nobody asked us. Fix it.",
                "WHY does the logo now sit a few millimetres to the left?? It looks ridiculous "
                "and our customers notice these things. I am extremely annoyed.",
                "Absolutely livid. The receipt now says 'Thank you!' instead of 'Thank you.' and I "
                "never changed it. Who thought this was okay?!",
            ),
            a(
                "Sorry for the surprise! The update added a new layout option; you can switch "
                "back under Settings > Receipts > Layout > Classic. Payments and totals are not "
                "affected.",
                after=(0.3, 3),
            ),
            c(
                "Fine. Switched it back. Please tell people before changing things.",
                "OK it's back to normal. Still annoyed.",
                after=(0.2, 3),
                p=0.6,
            ),
        ),
        greet=False,
    ),
    Scenario(
        "vague_one_liner",
        "low",
        (1, 2),
        OTH,
        NONE,
        8,
        ("help", "not working", "?", "issue", "question"),
        (
            c(
                "it doesnt work",
                "help pls",
                "not working",
                "can someone look at this",
                "???",
                "having an issue",
                "call me back",
            ),
        ),
        statuses=("new", "open"),
        greet=False,
        noise_previous=0.0,
    ),
    Scenario(
        "sarcasm_low",
        "low",
        (2,),
        OTH,
        NONE,
        4,
        ("Love the 3am emails", "Great timing on the maintenance notice", "Thanks for the survey"),
        (
            c(
                "Thanks SO much for the maintenance email at 3:12 am. Really loved being woken up. "
                "Could those come during the day?",
                "Oh wonderful, a 25-question satisfaction survey after a 30-second chat. Exactly "
                "how I wanted to spend my lunch break. Can I opt out?",
            ),
            a(
                "Fair point, sorry about that! I've switched your notifications to business hours "
                "only.",
                "Ha, understood. I've opted you out of surveys.",
                after=(0.5, 6),
            ),
            c("Appreciated. Thanks.", after=(0.2, 4), p=0.5),
        ),
    ),
]

EN_MEDIUM: list[Scenario] = [
    Scenario(
        "printer_offline",
        "medium",
        (3, 3, 4),
        HW,
        DEG,
        7,
        (
            "Receipt printer keeps going offline",
            "P80 printer disconnects",
            "Printer offline every morning",
        ),
        (
            c(
                "Our receipt printer keeps dropping off. Card payments work but we can't print "
                "receipts, so we write them by hand when people ask.",
                "Every morning the P80 shows offline in the app and I have to unplug it a few "
                "times before it comes back.",
            ),
            a(
                "Sorry about that. Is the printer on Wi-Fi or ethernet? Could you also send a "
                "photo of the self-test page (hold the feed button while switching it on)?",
                after=(0.5, 5),
            ),
            c(
                "It's on Wi-Fi. The self-test page says IP {ip}, photo attached.",
                "Wi-Fi. Photo of the test page attached, it shows {ip}.",
                after=(2, 10),
            ),
            a(
                "Thanks. That address is in the dynamic range, so it changes overnight. Please "
                "reserve it in your router or switch to ethernet; steps are in the article I "
                "linked.",
                after=(0.5, 6),
            ),
            c(
                "Switched it to ethernet, it stayed online all day.",
                "Router setting done. Fingers crossed.",
                after=(4, 20),
            ),
            a("Great, I'll keep this open a couple of days just in case.", after=(0.5, 4), p=0.6),
            c("Still fine two days later. You can close it.", after=(30, 50), p=0.5),
        ),
    ),
    Scenario(
        "payout_delayed",
        "medium",
        (3, 4, 4),
        BIL,
        DEG,
        7,
        ("Payout hasn't arrived", "Missing deposit from {weekday}", "Payout {payout_id} delayed"),
        (
            c(
                "Our payout of ${amount} from {weekday} hasn't shown up in the bank. It usually "
                "arrives in two days.",
                "The deposit for {weekday}'s sales (${amount}) is missing. Can you check?",
            ),
            a(
                "I can see payout {payout_id}. It was held for a routine review because it was "
                "larger than usual. I've asked the payments team to look at it.",
                after=(2, 28),
            ),
            c(
                "Any update? We need it for supplier payments on Friday.",
                "Following up on this, still nothing in the account.",
                after=(18, 30),
            ),
            a(
                "The review is done and the payout was released this morning; it should land "
                "within one business day.",
                after=(2, 8),
            ),
            c("It's arrived. Thanks.", after=(20, 30), p=0.6),
        ),
        statuses=("solved", "pending"),
    ),
    Scenario(
        "reader_pairing",
        "medium",
        (3, 3, 4),
        HW,
        DEG,
        7,
        (
            "Go reader won't pair",
            "Bluetooth pairing fails with the card reader",
            "Second reader not connecting",
        ),
        (
            c(
                "Our second Go reader won't pair with the iPad. The first one works, so we can "
                "still take cards on one register, but the queue is long.",
                "Bought a second reader for the weekend market and it refuses to connect. We're "
                "down to one checkout.",
            ),
            a(
                "Could you make sure it's charged, hold the button until the lights flash, then "
                "go to Settings > Hardware > Pair reader?",
                after=(0.3, 4),
            ),
            c(
                "Tried that three times, it shows 'Pairing failed (code 12)'.",
                "Did exactly that, it says code 12.",
                after=(0.5, 6),
            ),
            a(
                "Code 12 means the reader is still bonded to another device. Hold the power "
                "button for ten seconds to reset it, then pair again.",
                after=(0.3, 4),
            ),
            c("That did it, both registers working now.", "Reset worked, thanks.", after=(0.3, 6)),
        ),
    ),
    Scenario(
        "invoice_overcharge",
        "medium",
        (3, 4),
        BIL,
        DEG,
        7,
        (
            "Charged for three terminals, we have two",
            "Invoice {invoice} looks wrong",
            "Overcharged on subscription",
        ),
        (
            c(
                "Invoice {invoice} charges us for three terminal licences but we only have two. "
                "Can you fix it?",
                "Our monthly invoice went up by ${amount2} and lists a third device we don't own.",
            ),
            a(
                "Thanks for flagging this. I'm moving it to our billing team, who can adjust "
                "invoices.",
                after=(0.5, 5),
            ),
            a(
                "Hi, billing team here. The third licence was added on the 3rd. Did someone add "
                "a device in the dashboard?",
                after=(4, 20),
                transfer=True,
            ),
            c(
                "No, we have only ever had two. Check the device list.",
                "Nobody added anything. Two terminals, always two.",
                after=(1, 8),
            ),
            a(
                "You're right: a test device from your setup call was never removed. I've "
                "removed it and issued a ${amount2} credit on your next invoice.",
                after=(1, 8),
            ),
            c("Thanks.", "Appreciate it.", after=(0.5, 6), p=0.5),
        ),
    ),
    Scenario(
        "verification_pending",
        "medium",
        (3, 4, 4),
        ONB,
        DEG,
        7,
        (
            "Account verification still pending",
            "Verification stuck",
            "Can't finish onboarding: documents",
        ),
        (
            c(
                "I uploaded our business registration three days ago and the account still says "
                "'verification pending'. We can take payments but payouts are on hold.",
                "Our verification has been pending since last week. Sales go through, but no "
                "money is being paid out.",
            ),
            a(
                "I checked: the document was cut off at the bottom so the registration number "
                "isn't visible. Could you upload a full scan?",
                after=(6, 28),
            ),
            c("Uploaded again, full page this time.", "New scan uploaded.", after=(1, 10)),
            a("Thanks, verification is complete and payouts are released.", after=(12, 30)),
            c("Great news, thanks.", after=(0.5, 5), p=0.5),
        ),
    ),
    Scenario(
        "app_crash_reports",
        "medium",
        (3, 3, 4),
        SW,
        DEG,
        7,
        (
            "App crashes when opening reports",
            "Reports tab closes the app",
            "Crash on Reports > Sales",
        ),
        (
            c(
                "Every time I tap Reports on the iPad app it closes. Checkout still works, it's "
                "just reporting.",
                "The app crashes whenever I open the sales report. Can't do my end-of-day numbers.",
            ),
            a(
                "Sorry about that. Which version are you on (Settings > About)? As a workaround, "
                "the same reports are on the web dashboard.",
                after=(0.5, 5),
            ),
            c(
                "Version 6.14.2. Web works but I prefer doing it on the iPad at close.",
                "6.14.2. The web version is a pain on my phone though.",
                after=(1, 8),
            ),
            a(
                "Thanks. That's a known crash in 6.14.2 with date ranges over 90 days. The fix "
                "ships in 6.14.3 this week; until then pick a shorter range.",
                after=(1, 8),
            ),
            c("Shorter range works. Thanks for the tip.", after=(1, 10), p=0.6),
        ),
    ),
    Scenario(
        "inventory_sync",
        "medium",
        (4,),
        SW,
        DEG,
        7,
        (
            "Inventory not syncing between locations",
            "Stock counts wrong at second shop",
            "Inventory sync issue",
        ),
        (
            c(
                "Stock counts at our second location don't update when we sell items. The first "
                "shop is fine.",
                channel="chat",
            ),
            a(
                "Let me check. Are both locations on the same item library, or did you copy the "
                "items?",
                after=(0.05, 0.3),
                channel="chat",
            ),
            c(
                "Same library I think? I'll have to ask my manager and email you.",
                after=(0.05, 0.3),
                channel="chat",
            ),
            c(
                "Following up from chat yesterday: we copied the items when we opened the second "
                "shop. Is that the problem?",
                after=(18, 30),
                channel="email",
            ),
            a(
                "Yes, copied items are tracked separately. I can merge them for you; reply 'yes' "
                "and we'll do it overnight.",
                after=(2, 20),
                channel="email",
            ),
            c("Yes please.", after=(0.5, 6), channel="email"),
            a(
                "Done. Counts now sync across both locations.",
                after=(10, 16),
                p=0.7,
                channel="email",
            ),
        ),
        statuses=("solved", "pending"),
    ),
    Scenario(
        "refund_reopen",
        "medium",
        (4,),
        BIL,
        DEG,
        7,
        (
            "Refund not showing for customer",
            "Customer refund missing",
            "Refunded a customer but they didn't get it",
        ),
        (
            c(
                "I refunded a customer ${amount} on {weekday} and they say nothing arrived. Can "
                "you check?",
                "A customer is asking where her ${amount} refund is. I did it on {weekday}.",
            ),
            a(
                "Refunds take five to ten business days to reach the cardholder, depending on "
                "their bank. I'll mark this solved, but reply if it hasn't arrived by next week.",
                after=(1, 6),
            ),
            c(
                "It's been over a week and the customer still has nothing. They're asking me for "
                "cash instead.",
                after=(150, 200),
                reopen=True,
            ),
            a(
                "I'm sorry. I traced it: the refund went to an expired card and bounced back to "
                "your balance. Refund the customer in cash and the ${amount} stays in your next "
                "payout.",
                after=(1, 8),
            ),
            c("OK, that works.", after=(0.5, 5), p=0.6),
        ),
    ),
]

EN_HARD_MEDIUM: list[Scenario] = [
    Scenario(
        "ambiguous_double_charge",
        "medium",
        (3, 4),
        BIL,
        DEG,
        3,
        ("Customer charged twice?", "Duplicate charge after app froze", "Two charges for one sale"),
        (
            c(
                "The app froze during a sale, the cashier tapped Charge again, and now the "
                "customer's statement shows two charges of ${amount}. Is that a billing thing or "
                "an app bug?"
            ),
            a(
                "I can see one completed charge and one authorisation that was voided "
                "automatically. The second one drops off their statement in a few days.",
                after=(0.5, 5),
            ),
            c(
                "So the customer doesn't need to do anything? They were pretty upset.",
                after=(0.3, 4),
            ),
            a(
                "Correct. If it's still there after seven days, send me the receipt number and "
                "I'll chase it.",
                after=(0.2, 3),
            ),
        ),
        hard_case=True,
    ),
    Scenario(
        "ambiguous_tax_display",
        "medium",
        (3,),
        SW,
        DEG,
        3,
        (
            "Tax added twice on some receipts",
            "Wrong totals on edited orders",
            "Receipt total higher than card charge",
        ),
        (
            c(
                "Some receipts show VAT twice on edited orders, so the printed total is higher "
                "than what the card was charged. Is this a billing problem or the app?"
            ),
            a(
                "It's a display bug in the receipt template when an order is edited after "
                "payment. The charge itself is correct. A fix is coming; meanwhile reprint from "
                "the web dashboard.",
                after=(1, 6),
            ),
            c("Ok, will reprint. Please let me know when it's fixed.", after=(0.3, 4)),
            a("The fix is live in 6.15.0.", after=(24, 48), p=0.6),
        ),
        hard_case=True,
    ),
    Scenario(
        "sarcasm_medium",
        "medium",
        (4,),
        SW,
        DEG,
        4,
        ("Brilliant update", "Thanks for moving the refund button", "Love the new checkout layout"),
        (
            c(
                "Brilliant update, really. Hiding the refund button behind three menus was exactly "
                "what my staff needed on a Saturday. Where is it now?",
                "Fantastic, the new checkout layout means my cashiers tap 'Cash' when they mean "
                "'Card' about every tenth sale. Truly innovative. Can we have the old one back?",
            ),
            a(
                "Sorry, that's frustrating. You can turn on 'Classic layout' under Settings > "
                "Register; refunds are also under the sale > More > Refund.",
                after=(0.5, 5),
            ),
            c(
                "Classic layout, great. Would have been nice to know before the weekend.",
                after=(0.3, 4),
            ),
            a("Fair. I've passed that on to the team.", after=(0.3, 4), p=0.5),
        ),
        hard_case=True,
        greet=False,
    ),
]

EN_HIGH: list[Scenario] = [
    Scenario(
        "terminal_down",
        "high",
        (6, 7),
        HW,
        BLK,
        4,
        (
            "Terminal not taking cards",
            "T2 terminal down: can't accept payments",
            "URGENT terminal error",
        ),
        (
            c(
                "Our T2 terminal stopped accepting cards an hour ago. It says 'Connection error "
                "54'. We've restarted it twice. Serial {serial}.",
                channel="email",
            ),
            a(
                "Sorry to hear that. I'm passing this to our hardware team, who can run remote "
                "diagnostics.",
                after=(0.3, 2),
                channel="email",
            ),
            a(
                "Hardware team here. Could you send the serial number and tell me whether the "
                "screen shows a red or orange icon?",
                after=(0.5, 3),
                transfer=True,
                channel="email",
            ),
            c(
                "I put the serial in my first message: {serial}. Red icon. We are cash only right "
                "now and turning people away.",
                after=(0.1, 1),
                channel="chat",
            ),
            a(
                "I'm escalating to our device replacement team.",
                after=(0.3, 2),
                transfer=True,
                p=0.6,
            ),
            c(
                "Calling because nobody has updated me. Still down. This is the third time I'm "
                "reaching out today.",
                after=(1, 3),
                channel="phone",
                wrap=False,
            ),
            a(
                "A replacement T2 ships overnight and arrives before 10 am. Meanwhile you can take "
                "payments with Tap to Pay in the app.",
                after=(0.3, 2),
            ),
        ),
        statuses=("open", "pending"),
        noise_previous=0.0,
    ),
    Scenario(
        "payouts_missing",
        "high",
        (6,),
        BIL,
        BLK,
        4,
        ("Payouts missing for a week", "No payouts since {weekday}", "Where are our payouts?"),
        (
            c(
                "We haven't received a payout in six days. ${amount} is outstanding and I have "
                "payroll on Friday.",
                "Nothing has been paid out since {weekday}. That's ${amount} and I need it for "
                "wages.",
            ),
            a(
                "I see your payouts are paused because the bank rejected the last deposit. Could "
                "you confirm your account details are correct?",
                after=(20, 30),
            ),
            c(
                "They're correct, nothing has changed. This happened last month too and you said "
                "it was fixed.",
                after=(1, 6),
            ),
            a(
                "Thanks, I've asked our payments team to retry. Marking this as solved.",
                after=(8, 26),
            ),
            c(
                "Reopening. Still nothing in the bank. I can't pay my staff.",
                after=(24, 48),
                reopen=True,
            ),
            a(
                "Payments specialist here. The bank returned the deposit with code R03. I've "
                "attached the exact wording to give your bank.",
                after=(2, 10),
                transfer=True,
            ),
            c(
                "We'll call the bank, but please, someone needs to follow this through properly.",
                after=(0.5, 5),
                p=0.6,
            ),
        ),
        statuses=("open",),
        repeats=((12, 25),),
    ),
    Scenario(
        "account_frozen",
        "high",
        (6, 7),
        ONB,
        BLK,
        4,
        (
            "Account suspended, can't take payments",
            "Why is our account frozen?",
            "Payments disabled on our account",
        ),
        (
            c(
                "This morning the register says 'Payments disabled: account under review'. We "
                "can't take a single card payment. We opened two weeks ago."
            ),
            a(
                "I'm sorry. Our risk team needs a few more documents to finish your verification: "
                "a utility bill and the owner's photo ID.",
                after=(1, 4),
            ),
            c(
                "I sent both of those during signup. Do I really have to send them again?",
                after=(0.2, 2),
            ),
            a(
                "Hi, risk team. To proceed, please upload a utility bill and the owner's photo ID.",
                after=(8, 26),
                transfer=True,
            ),
            c(
                "I've now been asked for the same documents twice. They're already uploaded. "
                "Every hour we're closed costs us.",
                after=(0.2, 2),
                channel="phone",
                wrap=False,
            ),
            a(
                "You're right, I found them in your file. The review is complete and payments are "
                "enabled again. I'm very sorry for the repeat request.",
                after=(1, 6),
            ),
            c("Thank you, finally.", after=(0.2, 3), p=0.5),
        ),
        statuses=("open", "pending"),
    ),
    Scenario(
        "checkout_freeze",
        "high",
        (6,),
        SW,
        BLK,
        4,
        (
            "App freezes at checkout after update",
            "Can't complete any sales",
            "Register stuck on 'Processing'",
        ),
        (
            c(
                "Since this morning's update the register freezes on 'Processing' for every sale. "
                "We've force-closed it a dozen times. Lunch rush starts in 30 minutes.",
                channel="chat",
            ),
            a(
                "Thanks for letting us know. Could you try logging out and back in?",
                after=(0.1, 0.5),
                channel="chat",
            ),
            c(
                "Done, no change. Still freezing on every single sale.",
                after=(0.1, 0.5),
                channel="chat",
            ),
            a("Moving this to our app engineers.", after=(0.1, 0.5), channel="chat"),
            a(
                "Engineering here. We see this for merchants on 6.15.0 with offline mode on. "
                "Turning off offline mode in Settings > Register unblocks you while we roll back.",
                after=(1, 3),
                transfer=True,
            ),
            c(
                "Turned it off and sales work again. We lost most of lunch though.",
                "That worked. Two hours of no sales on a Saturday, though.",
                after=(0.5, 2),
            ),
        ),
        statuses=("open", "pending"),
    ),
    Scenario(
        "double_charge_many",
        "high",
        (5, 6),
        BIL,
        DEG,
        4,
        ("Customers charged twice", "Duplicate charges on many cards", "Double charges yesterday"),
        (
            c(
                "At least eight customers have called saying they were charged twice yesterday. "
                "I need this sorted, they're angry with us. Call me on {phone} if easier."
            ),
            a("I'm transferring you to our disputes team.", after=(0.5, 4)),
            a(
                "Hello from the disputes team. Can you give me the date, the approximate times "
                "and the amounts?",
                after=(6, 26),
                transfer=True,
            ),
            c(
                "As I already told your colleague: yesterday, between 12 and 2 pm, amounts "
                "between $8 and $40. Eight customers so far, probably more.",
                after=(0.3, 3),
            ),
            a(
                "Thanks. I've confirmed 23 duplicate charges caused by a gateway timeout; they "
                "reverse automatically within three business days. I'll send you a list.",
                after=(1, 6),
            ),
            c("The list still hasn't come. Customers keep asking.", after=(20, 30)),
            a("Apologies, sent to {email} just now.", after=(0.5, 4), p=0.7),
        ),
        statuses=("open", "pending"),
    ),
    Scenario(
        "hardware_not_arrived",
        "high",
        (5, 6),
        ONB,
        BLK,
        4,
        (
            "Hardware hasn't arrived, opening on {weekday}",
            "Still no terminals for opening",
            "Where is our hardware order {order}?",
        ),
        (
            c(
                "We open on {weekday} and our hardware order {order} still hasn't arrived. "
                "Tracking hasn't changed in five days."
            ),
            a("I've contacted the carrier and will update you within 24 hours.", after=(10, 28)),
            c("No update. We open in two days and have no way to take payments.", after=(24, 30)),
            a(
                "Logistics team here. The parcel was damaged in transit; a replacement goes out "
                "by express today.",
                after=(2, 8),
                transfer=True,
            ),
            c(
                "Please make sure it actually arrives. This is the third time I've written about "
                "this order.",
                after=(0.5, 4),
            ),
        ),
        statuses=("open",),
        repeats=((3, 9),),
    ),
]

EN_HARD_HIGH: list[Scenario] = [
    Scenario(
        "polite_blocked",
        "high",
        (5,),
        HW,
        BLK,
        6,
        (
            "Card reader not working",
            "Small issue with our reader",
            "Reader question when you have a moment",
        ),
        (
            c(
                "Sorry to bother you. Our only card reader stopped turning on yesterday, so for "
                "now we're cash only. No rush, I know you're busy. Thank you!",
                "Hope you're having a nice day. Our Go reader won't charge any more, which means "
                "we can't take card payments at all at the moment. Whenever you get a chance, "
                "thanks so much.",
            ),
            a(
                "Thanks for your patience. Could you try a different cable and wall plug?",
                after=(26, 40),
            ),
            c(
                "Thank you! I tried two cables and two outlets, still nothing. Sorry for the "
                "trouble. We've been turning away card customers but it's okay.",
                "Thanks for getting back to me. Tried other cables and sockets, no luck. Card "
                "customers are going elsewhere, but don't worry about it.",
                after=(1, 6),
            ),
            a("Thanks for checking. I'll arrange a replacement reader.", after=(8, 28)),
            c("Thank you so much, really appreciate it.", after=(0.5, 4), p=0.6),
        ),
        hard_case=True,
        statuses=("open", "pending"),
    ),
    Scenario(
        "short_repeat_contact",
        "high",
        (5,),
        BIL,
        DEG,
        7,
        ("Payout missing", "Late payout", "Payout not received"),
        (
            c(
                "Payout didn't arrive today.",
                "No deposit this morning, can you check?",
                "Payout not in the bank.",
            ),
            a("Checking now.", "Looking into it.", after=(1, 6), p=0.5),
        ),
        hard_case=True,
        statuses=("open",),
        repeats=((4, 12), (14, 26)),
        greet=False,
        noise_previous=0.0,
    ),
    Scenario(
        "repeat_after_transfer",
        "high",
        (5, 6),
        HW,
        DEG,
        6,
        ("Receipt printer printing blank", "Blank receipts from P80", "Printer prints nothing"),
        (
            c(
                "Our receipt printer prints blank receipts. Model P80, serial {serial}. I already "
                "replaced the paper roll, cleaned the print head and ran the self-test, which "
                "also comes out blank."
            ),
            a("Thanks, transferring you to our hardware team.", after=(0.5, 4)),
            a(
                "Hi from hardware. Could you tell me the model and serial number, and whether "
                "you've tried a new paper roll?",
                after=(2, 20),
                transfer=True,
            ),
            c(
                "It's all in my first message: P80, serial {serial}, new roll, cleaned head, "
                "self-test blank.",
                after=(0.3, 4),
            ),
            a("I'm moving you to our replacements team.", after=(1, 6)),
            a(
                "Replacements here. To get started, please send the serial number and describe "
                "the issue.",
                after=(2, 20),
                transfer=True,
            ),
            c(
                "For the third time: P80, {serial}, printing blank, new roll, cleaned head, "
                "self-test blank.",
                after=(0.3, 4),
            ),
            a(
                "Sorry for making you repeat this. A replacement ships today and arrives in two "
                "days.",
                after=(0.5, 4),
            ),
        ),
        hard_case=True,
        statuses=("open", "pending"),
    ),
    Scenario(
        "sarcasm_high",
        "high",
        (5, 6),
        BIL,
        DEG,
        3,
        (
            "Payouts late, what a surprise",
            "Third late payout this month",
            "Payout delayed (shocking)",
        ),
        (
            c(
                "Wow, payout late again. Third time this month. Really loving the consistency. My "
                "landlord is less impressed."
            ),
            a("Sorry about this. I see the payout is on hold for review.", after=(20, 30)),
            c(
                "Oh good, a review. Super helpful. Any chance someone could tell me when I'll "
                "actually get my money?",
                after=(0.5, 4),
            ),
            a(
                "Payments team here: the hold is lifted and the funds arrive tomorrow.",
                after=(4, 20),
                transfer=True,
            ),
            c("Amazing. Can't wait to see if that's true.", after=(0.5, 4), p=0.6),
        ),
        hard_case=True,
        statuses=("open", "pending"),
        repeats=((8, 20),),
        greet=False,
    ),
]

# --- Turkish -----------------------------------------------------------------

TR: list[Scenario] = [
    Scenario(
        "tr_invoice_copy",
        "low",
        (1, 1, 2),
        BIL,
        NONE,
        6,
        ("Fatura kopyası", "Ekim ayı faturası", "{invoice} numaralı fatura"),
        (
            c(
                "Muhasebecimiz ekim ayı faturasının PDF halini istiyor. {email} adresine "
                "gönderebilir misiniz?",
                "İyi günler, {invoice} numaralı faturanın bir kopyasına ihtiyacım var.",
                "Aylık abonelik faturamızı panelde bulamadım, e-postayla iletebilir misiniz?",
            ),
            a(
                "Faturayı kayıtlı e-posta adresinize gönderdim. Tüm faturalarınıza Hesap > "
                "Faturalandırma menüsünden de ulaşabilirsiniz.",
                after=(0.5, 6),
            ),
            c("Teşekkürler, ulaştı.", "Çok teşekkür ederim.", after=(0.3, 6), p=0.5),
        ),
        language="tr",
    ),
    Scenario(
        "tr_receipt_logo",
        "low",
        (1, 2),
        SW,
        NONE,
        6,
        ("Fişe logo ekleme", "Fişlerde logo", "Fiş üst bilgisi"),
        (
            c(
                "Fişlerin üstünde dükkânımızın logosunun çıkmasını istiyoruz. Bunu nereden "
                "ayarlayabilirim?",
                "Fişe logo koymak mümkün mü? Ayarlarda göremedim.",
                "{merchant} logosunu fişlere eklemek istiyoruz, nasıl yapabiliriz?",
            ),
            a(
                "Ayarlar > Fişler > Üst bilgi görseli kısmından PNG veya JPG yükleyebilirsiniz. "
                "Termal yazıcı görseli siyah beyaz basar.",
                after=(0.3, 4),
            ),
            c("Buldum, çok güzel oldu. Teşekkürler!", "Oldu, sağ olun.", after=(0.2, 5), p=0.6),
        ),
        language="tr",
    ),
    Scenario(
        "tr_add_staff",
        "low",
        (1, 2),
        ONB,
        NONE,
        6,
        ("Yeni personel ekleme", "Kasiyer hesabı açma", "Çalışanlara ayrı şifre"),
        (
            c(
                "Yeni bir kasiyer aldık. Ona sınırlı yetkili ayrı bir giriş nasıl tanımlarım?",
                "Her çalışanın kendi PIN'i olsun istiyoruz, nasıl yapabiliriz?",
                "İki yeni çalışanımızı kasaya tanımlamamız gerekiyor. En doğru yol hangisi?",
            ),
            a(
                "Ekip > Üyeler > Üye ekle adımlarını izleyip 'Kasiyer' rolünü seçmeniz yeterli. "
                "Çalışanınıza 4 haneli bir PIN tanımlanır.",
                after=(0.2, 4),
            ),
            c("Tamamdır, ekledim. Sağ olun.", "Çok kolaymış, teşekkürler.", after=(0.2, 5), p=0.5),
        ),
        language="tr",
    ),
    Scenario(
        "tr_vague_one_liner",
        "low",
        (1, 2),
        OTH,
        NONE,
        4,
        ("yardım", "sorun", "acil", "?", "merhaba"),
        (
            c(
                "çalışmıyor",
                "yardım",
                "bakabilir misiniz",
                "sorun var",
                "olmuyor",
                "beni arayın lütfen",
            ),
        ),
        language="tr",
        hard_case=True,
        statuses=("new", "open"),
        greet=False,
        noise_previous=0.0,
    ),
    Scenario(
        "mixed_language_low",
        "low",
        (1, 2),
        HW,
        NONE,
        4,
        ("Printer paper jam", "Yazıcıda paper jam uyarısı", "Receipt printer sıkışma"),
        (
            c(
                "Receipt printer sürekli 'paper jam' diyor ama kağıt düzgün takılı. Roll'u yeni "
                "değiştirdim, normal mi?",
                "Selam, P80 printer'da 'cover open' hatası çıkıyor. Kapak kapalı aslında. Any "
                "idea?",
            ),
            a(
                "Kağıt rulosunun termal yüzü dışa bakmalı; ters takılınca bu uyarı çıkıyor. "
                "Kapağı açıp ruloyu çevirip tekrar dener misiniz?",
                after=(0.3, 3),
            ),
            c("Evet ters takmışım, thanks! Şimdi çalışıyor.", "Oldu, thank you!", after=(0.1, 2)),
        ),
        language="tr",
        hard_case=True,
    ),
    Scenario(
        "tr_printer_offline",
        "medium",
        (3, 4),
        HW,
        DEG,
        5,
        (
            "Fiş yazıcısı sürekli bağlantıyı kesiyor",
            "Yazıcı çevrimdışı görünüyor",
            "P80 yazıcı sorunu",
        ),
        (
            c(
                "Fiş yazıcımız gün içinde birkaç kez çevrimdışı oluyor. Kartla ödeme alabiliyoruz "
                "ama fiş basamıyoruz, müşteriler fiş isteyince elle yazıyoruz.",
                "Her sabah uygulamada yazıcı çevrimdışı görünüyor, birkaç kez fişini çekip takmam "
                "gerekiyor.",
            ),
            a(
                "Yazıcı Wi-Fi'a mı yoksa kabloyla mı bağlı? Açarken besleme tuşuna basılı tutup "
                "bir test sayfası basarak fotoğrafını gönderebilir misiniz?",
                after=(0.5, 5),
            ),
            c(
                "Wi-Fi'a bağlı. Test sayfasının fotoğrafı ekte, IP adresi {ip} yazıyor.",
                after=(2, 10),
            ),
            a(
                "Teşekkürler. IP adresi her gece değişiyor gibi görünüyor. Modeminizden bu IP'yi "
                "sabitlemenizi ya da yazıcıyı kabloyla bağlamanızı öneririm.",
                after=(0.5, 6),
            ),
            c(
                "Kabloyla bağladık, bütün gün sorun çıkmadı. Teşekkürler.",
                "Modemden sabitledik, şimdilik sorun yok.",
                after=(4, 20),
            ),
        ),
        language="tr",
    ),
    Scenario(
        "tr_payout_delayed",
        "medium",
        (3, 4),
        BIL,
        DEG,
        5,
        ("Ödeme hesaba geçmedi", "{weekday_tr} günkü ödeme gelmedi", "Para transferi gecikti"),
        (
            c(
                "{weekday_tr} günü yapılması gereken {amount_tr} TL'lik ödeme hâlâ hesabımıza "
                "geçmedi. Normalde iki gün içinde geliyordu.",
                "{weekday_tr} satışlarının ödemesi ({amount_tr} TL) yatmadı, kontrol edebilir "
                "misiniz?",
            ),
            a(
                "Ödemenin, tutarı her zamankinden yüksek olduğu için rutin incelemeye alındığını "
                "görüyorum. Ödeme ekibimize ilettim.",
                after=(3, 28),
            ),
            c(
                "Bir gelişme var mı? Cuma günü tedarikçilere ödeme yapmamız gerekiyor.",
                after=(18, 30),
            ),
            a(
                "İnceleme tamamlandı, ödeme bu sabah gönderildi. Bir iş günü içinde hesabınızda "
                "olur.",
                after=(2, 8),
            ),
            c("Geldi, teşekkürler.", after=(20, 30), p=0.5),
        ),
        language="tr",
        statuses=("solved", "pending"),
    ),
    Scenario(
        "tr_terminal_down",
        "high",
        (6, 7),
        HW,
        BLK,
        4,
        ("Terminal kart kabul etmiyor", "ACİL: T2 terminal arızası", "Kartla ödeme alamıyoruz"),
        (
            c(
                "Bir saattir T2 terminalimiz kart kabul etmiyor, ekranda 'Connection error 54' "
                "yazıyor. İki kez yeniden başlattık. Seri no: {serial}.",
                channel="email",
            ),
            a(
                "Çok üzgünüz. Talebinizi uzaktan test yapabilen donanım ekibimize aktarıyorum.",
                after=(0.3, 2),
                channel="email",
            ),
            a(
                "Merhaba, donanım ekibinden yazıyorum. Cihazın seri numarasını ve ekranda kırmızı "
                "mı turuncu mu bir simge olduğunu iletebilir misiniz?",
                after=(0.5, 3),
                transfer=True,
                channel="email",
            ),
            c(
                "Seri numarasını ilk mesajda yazmıştım: {serial}. Kırmızı simge var. Şu an sadece "
                "nakit alıyoruz, müşterileri geri çeviriyoruz.",
                after=(0.1, 1),
                channel="chat",
            ),
            c(
                "Kimse dönüş yapmadığı için arıyorum. Hâlâ çalışmıyor, bugün üçüncü kez "
                "ulaşıyorum.",
                after=(1, 3),
                channel="phone",
                wrap=False,
            ),
            a(
                "Yarın sabah 10'dan önce elinizde olacak şekilde yeni bir T2 gönderiyoruz. O "
                "zamana kadar uygulamadaki Telefona Dokun özelliğiyle ödeme alabilirsiniz.",
                after=(0.3, 2),
            ),
        ),
        language="tr",
        statuses=("open", "pending"),
        noise_previous=0.0,
    ),
    Scenario(
        "tr_account_frozen",
        "high",
        (6,),
        ONB,
        BLK,
        4,
        ("Hesabımız askıya alındı", "Ödeme alma kapatıldı", "Hesap incelemesi"),
        (
            c(
                "Bu sabah kasada 'Ödemeler devre dışı: hesap incelemede' uyarısı çıktı. Tek bir "
                "kartlı ödeme bile alamıyoruz. İki hafta önce açıldık."
            ),
            a(
                "Risk ekibimizin doğrulamayı tamamlamak için birkaç belgeye daha ihtiyacı var: "
                "işletme sahibinin kimliği ve bir fatura (elektrik, su vb.).",
                after=(1, 4),
            ),
            c(
                "Bu belgeleri kayıt olurken zaten yükledim. Gerçekten tekrar mı göndermem "
                "gerekiyor?",
                after=(0.2, 2),
            ),
            a(
                "Merhaba, risk ekibi. İşleme devam edebilmemiz için kimlik ve adres belgesi "
                "yüklemeniz gerekiyor.",
                after=(8, 26),
                transfer=True,
            ),
            c(
                "Aynı belgeler ikinci kez isteniyor, zaten sistemde var. Kapalı kaldığımız her "
                "saat bize para kaybettiriyor.",
                after=(0.2, 2),
                channel="phone",
                wrap=False,
            ),
            a(
                "Haklısınız, belgeleri dosyanızda buldum. İnceleme tamamlandı ve ödemeler yeniden "
                "açıldı. Tekrar istediğimiz için özür dileriz.",
                after=(1, 6),
            ),
        ),
        language="tr",
        statuses=("open", "pending"),
    ),
    Scenario(
        "tr_polite_blocked",
        "high",
        (5,),
        HW,
        BLK,
        3,
        ("Kart okuyucu açılmıyor", "Küçük bir sorun", "Müsait olduğunuzda"),
        (
            c(
                "Rahatsız ettiğim için kusura bakmayın. Tek kart okuyucumuz dünden beri açılmıyor, "
                "şimdilik sadece nakit alıyoruz. Acelesi yok, yoğun olduğunuzu biliyorum. "
                "Şimdiden teşekkürler!"
            ),
            a(
                "Sabrınız için teşekkürler. Farklı bir kablo ve priz deneyebilir misiniz?",
                after=(26, 40),
            ),
            c(
                "Çok teşekkür ederim. İki farklı kablo ve iki farklı priz denedim, yine açılmadı. "
                "Kartla ödemek isteyen müşterileri geri çeviriyoruz ama sorun değil.",
                after=(1, 6),
            ),
            a("Kontrol ettiğiniz için teşekkürler, yeni bir okuyucu gönderiyorum.", after=(8, 28)),
        ),
        language="tr",
        hard_case=True,
        statuses=("open", "pending"),
    ),
    Scenario(
        "mixed_language_high",
        "high",
        (6,),
        HW,
        BLK,
        2,
        ("T2 terminal error", "Terminal çalışmıyor, urgent"),
        (
            c(
                "T2 terminal 'Connection error 54' veriyor, kart ödemesi alamıyoruz. Restart "
                "attık, olmadı."
            ),
            a("Talebinizi donanım ekibimize aktarıyorum.", after=(0.3, 2)),
            a(
                "Hi, hardware team here (English only, sorry). Could you send the serial number?",
                after=(0.5, 3),
                transfer=True,
                wrap=False,
            ),
            c(
                "Serial ilk mesajda yoktu ama işte: {serial}. Still not working, şu an sadece "
                "nakit alıyoruz.",
                after=(0.1, 1),
            ),
            c(
                "Tekrar arıyorum, hâlâ çalışmıyor. Please send a replacement asap.",
                after=(1, 3),
                channel="phone",
                wrap=False,
            ),
            a("Replacement ships today and arrives tomorrow morning.", after=(0.3, 2), wrap=False),
        ),
        language="tr",
        hard_case=True,
        statuses=("open",),
        greet=False,
    ),
]

SCENARIOS: list[Scenario] = [
    *EN_LOW,
    *(replace(s, hard_case=True) for s in (*EN_HARD_LOW, *EN_HARD_MEDIUM, *EN_HARD_HIGH)),
    *EN_MEDIUM,
    *EN_HIGH,
    *TR,
]


# ---------------------------------------------------------------------------
# Slot values. All invented.
# ---------------------------------------------------------------------------

MERCHANT_A = (
    "Blue Fern",
    "Harbor Lane",
    "Copper Kettle",
    "Maple & Rye",
    "Little Orchard",
    "Sunday Crumb",
    "Northgate",
    "Juniper",
    "Old Mill",
    "Saltbox",
    "Tidewater",
    "Red Lantern",
    "Brass Button",
    "Willow Street",
    "Clover Hill",
    "Quarry Road",
    "Pine Hollow",
    "Fig & Thistle",
    "Lantern Row",
    "Driftwood",
)
MERCHANT_B = (
    "Bakery",
    "Coffee",
    "Books",
    "Deli",
    "Barbers",
    "Florist",
    "Pizza",
    "Wine Bar",
    "Bike Shop",
    "Market",
    "Taproom",
    "Noodle House",
    "Boutique",
    "Pet Supply",
    "Hardware",
)
MERCHANT_TR_A = (
    "Mavi Kapı",
    "Çınaraltı",
    "Eski Değirmen",
    "Lale",
    "Kumru",
    "Yıldız",
    "Martı",
    "Defne",
    "Ilgaz",
    "Papatya",
    "Güneşli",
    "Köşebaşı",
)
MERCHANT_TR_B = (
    "Fırını",
    "Kahvecisi",
    "Kırtasiye",
    "Şarküteri",
    "Berber",
    "Çiçekçilik",
    "Pide Salonu",
    "Büfe",
    "Kitabevi",
    "Manav",
)
FIRST = (
    "Alex",
    "Jordan",
    "Sam",
    "Riley",
    "Morgan",
    "Casey",
    "Jamie",
    "Taylor",
    "Robin",
    "Avery",
    "Quinn",
    "Drew",
    "Elliot",
    "Harper",
    "Rowan",
    "Sasha",
)
LAST = (
    "Fernwood",
    "Ashby",
    "Calloway",
    "Brightwater",
    "Dunmore",
    "Hollis",
    "Kestrel",
    "Larkin",
    "Merriweather",
    "Penhale",
    "Quillon",
    "Rosslyn",
    "Thorne",
    "Wexley",
)
FIRST_TR = (
    "Ayşe",
    "Mehmet",
    "Zeynep",
    "Emre",
    "Elif",
    "Burak",
    "Selin",
    "Oğuz",
    "Gülşen",
    "Çağrı",
    "Deniz",
    "Hakan",
    "Şule",
    "Ömer",
    "İrem",
    "Tuğba",
)
LAST_TR = (
    "Yılmaz",
    "Kaya",
    "Demir",
    "Şahin",
    "Çelik",
    "Aydın",
    "Aksoy",
    "Erdem",
    "Polat",
    "Güneş",
    "Tekin",
    "Ilıcak",
)
STAFF = ("Mia", "Noor", "Lucia", "Ivy", "Hana", "Rosa")
AGENTS = ("Priya", "Marcus", "Jonas", "Lena", "Tomás", "Hana", "Wes", "Ines")
AGENTS_TR = ("Ece", "Kerem", "Nil", "Tolga", "Sena")
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday")
WEEKDAYS_TR = ("Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma")

GREET = ("Hi,", "Hello,", "Hi team,", "Hey there,", "Good morning,", "")
GREET_TR = ("Merhaba,", "İyi günler,", "Selam,", "Merhabalar,", "")
SIGN = (
    "\n\n{first}",
    "\n\nThanks,\n{first}\n{merchant}",
    "\n\n{first} {last}, {merchant}",
    "\n\nBest,\n{first}",
    "",
)
SIGN_TR = ("\n\n{first}", "\n\nTeşekkürler,\n{first} {last}", "\n\nİyi çalışmalar,\n{merchant}", "")
GREETING_WORDS = ("hi", "hello", "hey", "good morning", "merhaba", "selam", "iyi günler")
CONTACT = ("\nYou can reach me on {phone}.", "\nMy direct email is {email}.", "\nPhone: {phone}")
CONTACT_TR = ("\nTelefonum: {phone}", "\nBana {email} adresinden de ulaşabilirsiniz.")

UNRELATED_PREVIOUS = (
    "Receipt paper order",
    "Question about tipping",
    "Login for new staff",
    "Changing store address",
    "VAT number on invoices",
    "Adding a second iPad",
    "Gift card setup",
    "Printing a barcode label",
)
UNRELATED_PREVIOUS_TR = (
    "Fiş rulosu siparişi",
    "Bahşiş ayarı",
    "Adres değişikliği",
    "Hediye kartı kurulumu",
)


_ASCII = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")


def _slots(rng: random.Random, sc: Scenario) -> dict[str, str]:
    tr = sc.language == "tr"
    if tr:
        first, last = rng.choice(FIRST_TR), rng.choice(LAST_TR)
        merchant = f"{rng.choice(MERCHANT_TR_A)} {rng.choice(MERCHANT_TR_B)}"
        phone = f"+90 500 000 {rng.randint(10, 99)} {rng.randint(10, 99)}"
        agent = rng.choice(AGENTS_TR)
    else:
        first, last = rng.choice(FIRST), rng.choice(LAST)
        merchant = f"{rng.choice(MERCHANT_A)} {rng.choice(MERCHANT_B)}"
        # 555-0100 to 555-0199 is reserved for fiction.
        phone = f"+1 (415) 555-01{rng.randint(0, 99):02d}"
        agent = rng.choice(AGENTS)
    email_name = f"{first}.{last}".translate(_ASCII).lower()
    return {
        "first": first,
        "last": last,
        "merchant": merchant,
        "email": f"{email_name}@example.com",
        "phone": phone,
        "agent": agent,
        "staff": rng.choice(STAFF),
        "serial": f"NW{rng.randint(100000, 999999)}",
        "amount": f"{rng.randint(300, 9800):,}.{rng.randint(0, 99):02d}",
        "amount2": f"{rng.randint(19, 89)}.00",
        "amount_tr": f"{rng.randint(4, 95)}.{rng.randint(100, 999)},{rng.randint(0, 99):02d}",
        "invoice": f"INV-2026-{rng.randint(10000, 99999)}",
        "order": f"HW-{rng.randint(100000, 999999)}",
        "payout_id": f"po_{rng.randint(10**7, 10**8 - 1)}",
        "ip": f"192.168.1.{rng.randint(20, 220)}",
        "weekday": rng.choice(WEEKDAYS),
        "weekday_tr": rng.choice(WEEKDAYS_TR),
    }


def _tokens(subject: str) -> set[str]:
    return {t for t in re.split(r"\W+", subject.lower()) if len(t) >= 3}


def _build(rng: random.Random, sc: Scenario, ticket_id: str, created: datetime) -> TicketHistory:
    s = _slots(rng, sc)
    tr = sc.language == "tr"
    subject = rng.choice(sc.subjects).format_map(s)
    default_channel = rng.choice(sc.channels)
    comments: list[Comment] = []
    transfers: list[datetime] = []
    reopens: list[datetime] = []
    at = created
    first_customer = True
    for beat in sc.beats:
        if beat.p < 1.0 and rng.random() >= beat.p:
            continue
        prev = at
        if comments:
            at = at + timedelta(hours=rng.uniform(*beat.after))
        at = at.replace(microsecond=0)
        body = rng.choice(beat.texts).format_map(s)
        if beat.wrap:
            body = _wrap(rng, beat.role, body, s, tr=tr, first=first_customer, greet=sc.greet)
        if beat.role is C:
            first_customer = False
        if beat.transfer:
            transfers.append((prev + (at - prev) / 2).replace(microsecond=0))
        if beat.reopen:
            reopens.append(at)
        comments.append(
            Comment(
                id=f"{ticket_id}-c{len(comments) + 1}",
                author_role=beat.role,
                body=body,
                created_at=at,
                channel=beat.channel or default_channel,
            )
        )
    previous: list[PreviousTicket] = []
    for i, (lo, hi) in enumerate(sc.repeats):
        prev_subject = subject if rng.random() < 0.6 else rng.choice(sc.subjects).format_map(s)
        previous.append(
            PreviousTicket(
                id=f"{ticket_id}-p{i + 1}",
                subject=prev_subject,
                created_at=created - timedelta(days=rng.randint(lo, hi), hours=rng.randint(0, 9)),
            )
        )
    if rng.random() < sc.noise_previous:
        pool = UNRELATED_PREVIOUS_TR if tr else UNRELATED_PREVIOUS
        options = [p for p in pool if not _tokens(p) & _tokens(subject)]
        previous.append(
            PreviousTicket(
                id=f"{ticket_id}-p{len(previous) + 1}",
                subject=rng.choice(options),
                created_at=created - timedelta(days=rng.randint(5, 28)),
            )
        )
    previous.sort(key=lambda p: p.created_at)
    return TicketHistory(
        ticket_id=ticket_id,
        subject=subject,
        status=rng.choice(sc.statuses),
        created_at=created,
        requester_id=f"req-{rng.randint(10000, 99999)}",
        url=URL.format(id=ticket_id),
        comments=comments,
        transfers=transfers,
        reopens=reopens,
        previous_tickets=previous,
    )


def _wrap(
    rng: random.Random,
    role: AuthorRole,
    body: str,
    s: dict[str, str],
    *,
    tr: bool,
    first: bool,
    greet: bool,
) -> str:
    if role is A:
        hello = f"Merhaba {s['first']}," if tr else f"Hi {s['first']},"
        team = "Northwind POS Destek" if tr else "Northwind POS Support"
        head = f"{hello}\n\n" if rng.random() < 0.7 else ""
        tail = f"\n\n{s['agent']} | {team}" if rng.random() < 0.8 else ""
        return head + body + tail
    if not first:
        return body
    head = ""
    if greet and not body.lower().startswith(GREETING_WORDS):
        hello = rng.choice(GREET_TR if tr else GREET)
        head = f"{hello} " if hello and rng.random() < 0.5 else (f"{hello}\n\n" if hello else "")
    contact = rng.choice(CONTACT_TR if tr else CONTACT) if rng.random() < 0.15 else ""
    sign = rng.choice(SIGN_TR if tr else SIGN) if greet else ""
    return (head + body + contact + sign).format_map(s)


def _label(sc: Scenario, ticket_id: str, rng: random.Random) -> GoldLabel:
    return GoldLabel(
        ticket_id=ticket_id,
        effort=sc.effort,
        gold_ces=rng.choice(sc.gold_ces),
        category=sc.category,
        business_impact=sc.impact,
        scenario=sc.slug,
        language=sc.language,
        hard_case=sc.hard_case,
    )


# ---------------------------------------------------------------------------
# The two fixed demonstration tickets.
# ---------------------------------------------------------------------------


def _demo_tickets() -> list[tuple[TicketHistory, GoldLabel]]:
    t0 = datetime(2026, 11, 24, 18, 5, tzinfo=UTC)
    escalation = TicketHistory(
        ticket_id="demo-escalation",
        subject="Card terminal down during dinner service",
        status="open",
        created_at=t0,
        requester_id="req-demo-2",
        url=URL.format(id="demo-escalation"),
        comments=[
            Comment(
                id="demo-escalation-c1",
                author_role=C,
                body=(
                    "Hi, our T2 terminal at Copper Kettle Bistro shows 'Connection error 54' "
                    "and won't take cards. We restarted it twice. Serial NW482913."
                ),
                created_at=t0,
                channel="email",
            ),
            Comment(
                id="demo-escalation-c2",
                author_role=A,
                body="Sorry about that! I'm moving this to our hardware team right away.",
                created_at=t0 + timedelta(minutes=30),
                channel="email",
            ),
            Comment(
                id="demo-escalation-c3",
                author_role=A,
                body="Hardware team here. Could you send me the terminal's serial number?",
                created_at=t0 + timedelta(minutes=55),
                channel="email",
            ),
            Comment(
                id="demo-escalation-c4",
                author_role=C,
                body=(
                    "It's in my first message: NW482913. We're in the middle of dinner "
                    "service and turning guests away. Please hurry."
                ),
                created_at=t0 + timedelta(minutes=62),
                channel="chat",
            ),
            Comment(
                id="demo-escalation-c5",
                author_role=A,
                body="Escalating to our device replacement team now.",
                created_at=t0 + timedelta(minutes=80),
                channel="chat",
            ),
            Comment(
                id="demo-escalation-c6",
                author_role=C,
                body=(
                    "Third time I'm reaching out tonight. Still down, cash only. Call me on "
                    "+1 (415) 555-0142 or write to sam.calloway@example.com."
                ),
                created_at=t0 + timedelta(minutes=110),
                channel="phone",
            ),
        ],
        transfers=[t0 + timedelta(minutes=45), t0 + timedelta(minutes=75)],
    )
    t1 = datetime(2026, 11, 25, 10, 12, tzinfo=UTC)
    first_contact = TicketHistory(
        ticket_id="demo-first-contact",
        subject="How do I reprint a receipt?",
        status="new",
        created_at=t1,
        requester_id="req-demo-1",
        url=URL.format(id="demo-first-contact"),
        comments=[
            Comment(
                id="demo-first-contact-c1",
                author_role=C,
                body=(
                    "Hello! First time writing in. A customer asked for a copy of yesterday's "
                    "receipt. Is there a way to reprint it from the register?\n\nThanks,\nRiley"
                ),
                created_at=t1,
                channel="web",
            ),
        ],
    )
    return [
        (
            first_contact,
            GoldLabel(
                ticket_id="demo-first-contact",
                effort="low",
                gold_ces=1,
                category=SW,
                business_impact=NONE,
                scenario="demo_first_contact",
                language="en",
                hard_case=False,
            ),
        ),
        (
            escalation,
            GoldLabel(
                ticket_id="demo-escalation",
                effort="high",
                gold_ces=7,
                category=HW,
                business_impact=BLK,
                scenario="demo_escalation",
                language="en",
                hard_case=False,
            ),
        ),
    ]


# ---------------------------------------------------------------------------


def build_dataset(seed: int = SEED) -> list[tuple[TicketHistory, GoldLabel]]:
    rng = random.Random(seed)
    jobs: list[tuple[Scenario, datetime]] = []
    for sc in SCENARIOS:
        for _ in range(sc.count):
            created = BASE_DATE + timedelta(
                days=rng.randint(0, SPREAD_DAYS),
                hours=rng.randint(0, 13),
                minutes=rng.randint(0, 59),
            )
            jobs.append((sc, created))
    # Interleave scenarios so ids carry no information about the template.
    rng.shuffle(jobs)
    out: list[tuple[TicketHistory, GoldLabel]] = []
    for n, (sc, created) in enumerate(jobs, start=1):
        ticket_id = f"nw-{1000 + n}"
        out.append((_build(rng, sc, ticket_id, created), _label(sc, ticket_id, rng)))
    out.extend(_demo_tickets())
    out.sort(key=lambda pair: (pair[0].created_at, pair[0].ticket_id))
    return out


def generate(out_dir: Path = DEFAULT_OUT, *, seed: int = SEED) -> tuple[Path, Path]:
    """Write tickets.jsonl and labels.jsonl into out_dir and return their paths."""
    pairs = build_dataset(seed)
    out_dir.mkdir(parents=True, exist_ok=True)
    tickets_path, labels_path = out_dir / "tickets.jsonl", out_dir / "labels.jsonl"
    tickets_path.write_text(
        "".join(t.model_dump_json() + "\n" for t, _ in pairs), encoding="utf-8", newline="\n"
    )
    labels_path.write_text(
        "".join(g.model_dump_json() + "\n" for _, g in pairs), encoding="utf-8", newline="\n"
    )
    return tickets_path, labels_path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--seed", type=int, default=SEED)
    args = parser.parse_args()
    tickets, labels = generate(args.out, seed=args.seed)
    pairs = build_dataset(args.seed)
    bands = {e: sum(g.effort == e for _, g in pairs) for e in ("low", "medium", "high")}
    tr = sum(g.language == "tr" for _, g in pairs)
    hard = sum(g.hard_case for _, g in pairs)
    print(f"wrote {len(pairs)} tickets to {tickets} and {labels}")
    print(f"bands {bands}, turkish {tr}, hard cases {hard}")


if __name__ == "__main__":
    main()
