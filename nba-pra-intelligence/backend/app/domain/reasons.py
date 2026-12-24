"""Every reason a player or line can be held back, in one place, in plain words."""

REASONS = {
    # Availability
    "OUT": "Ruled out",
    "AVAILABILITY_UNRESOLVED": "Listed as questionable or doubtful",
    "AVAILABILITY_UNKNOWN": "No submitted injury report covers this team yet",
    "INJURY_REPORT_STALE": "The injury report is too old",
    "TEAMMATE_UNCERTAIN": "Falls below the floor if an uncertain teammate's status goes the other way",
    # Data and model
    "INSUFFICIENT_HISTORY": "Not enough recent games to forecast",
    "NOT_IN_ROTATION": "Has not played in the team's last ten games",
    "STATS_STALE": "The team's latest box score is missing",
    "NO_MODEL": "No trained model yet",
    "MODEL_NOT_VALIDATED": "The model has not passed its validation checks",
    "RANGE_UNSUPPORTED": "Too little evidence that probabilities in this range are accurate",
    "LOW_CONFIDENCE": "Evidence quality is too low for this ticket",
    "BELOW_FLOOR": "Probability is below this ticket's floor",
    # Market
    "NO_QUOTE": "No price from the reference book",
    "QUOTE_STALE": "The price is too old",
    "QUOTE_UNCONFIRMED": "Imported price has not been confirmed by you",
    "BOOK_UNVERIFIED": "Feed prices have not been checked against the app yet",
    "NOT_A_MILESTONE": "Not a 5-point milestone, or it can push",
    "NEGATIVE_EV": "The price is worse than the estimated chance",
    # Selection
    "GAME_STARTED": "The game has started",
    "NOT_TOP_FOUR": "Outside the team's top four",
    "NOT_CHOSEN_OTHER_LINE": "Another line for this player was used",
    "NOT_CHOSEN_GAME_LIMIT": "This game already has the maximum number of legs",
    "NOT_CHOSEN_TARGET_FILLED": "Qualified, but the ticket filled with stronger combinations",
}

# Missing only these still makes a useful research preview. Everything else is a real problem.
PREVIEW_OK = {"NO_QUOTE", "QUOTE_STALE", "QUOTE_UNCONFIRMED", "BOOK_UNVERIFIED", "NEGATIVE_EV",
              "MODEL_NOT_VALIDATED", "RANGE_UNSUPPORTED", "AVAILABILITY_UNKNOWN", "INJURY_REPORT_STALE",
              "LOW_CONFIDENCE"}


def explain(codes: list[str]) -> list[dict[str, str]]:
    return [{"code": c, "text": REASONS[c]} for c in codes]
