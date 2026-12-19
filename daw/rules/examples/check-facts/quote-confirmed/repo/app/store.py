import json


def save(state, path):
    with open(path, "w") as fh:
        json.dump(state, fh)
