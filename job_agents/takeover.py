"""Relay a live browser view to the user when a site asks for a human."""

import json


class Relay:
    def __init__(self, redis):
        self.redis = redis

    def put_frame(self, run_id: str, jpeg: bytes):
        self.redis.set(f"ap:frame:{run_id}", jpeg, ex=30)

    def get_frame(self, run_id: str) -> bytes | None:
        return self.redis.get(f"ap:frame:{run_id}")

    def push_input(self, run_id: str, event: dict):
        key = f"ap:input:{run_id}"
        if self.redis.llen(key) < 200:
            self.redis.rpush(key, json.dumps(event))
            self.redis.expire(key, 600)

    def pop_inputs(self, run_id: str) -> list[dict]:
        events = []
        while raw := self.redis.lpop(f"ap:input:{run_id}"):
            events.append(json.loads(raw))
        return events

    def clear(self, run_id: str):
        self.redis.delete(f"ap:frame:{run_id}", f"ap:input:{run_id}")
