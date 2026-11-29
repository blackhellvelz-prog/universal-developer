"""Minimal grid game for a deterministic gameplay probe."""

def play(moves):
    hero = (0, 0)
    secret = False
    vectors = {"e": (1, 0), "s": (0, 1), "w": (-1, 0), "n": (0, -1)}
    for move in moves:
        dx, dy = vectors[move]
        candidate = (hero[0] + dx, hero[1] + dy)
        if all(0 <= position <= 2 for position in candidate) and candidate != (1, 1):
            hero = candidate
        secret = secret or hero == (2, 2)
    return {"hero": hero, "secret": secret}


if __name__ == "__main__":
    import json
    import sys

    print(json.dumps(play(sys.argv[1])))
