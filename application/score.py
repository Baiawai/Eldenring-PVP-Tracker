"""Score calculation shared by legacy, mode, and character statistics.

Missing or unclassified results are deliberately neutral: the tracker cannot
establish the player's responsibility from either counter.
"""


def calculate_score(victory, defeat, draw, opponent_left, game_closed):
    """Return the score from the recorded outcomes with an attributable weight."""
    return round((3 * victory - 2 * defeat + draw + 0.5 * opponent_left - game_closed) / 30, 2)
