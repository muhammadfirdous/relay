"""Create a webhook event before enqueueing it."""


def make_event(name: str, data: dict) -> dict:
    return {"name": name, "data": data}
