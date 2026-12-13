"""Redis queue that paces each user's applications so employers see human-like traffic."""

import json
import os
import random
import time
from uuid import uuid4

LOCK_SECONDS = 1500


def connect():
    url = os.environ.get("REDIS_URL")
    if url:
        import redis

        return redis.Redis.from_url(url)
    try:
        import fakeredis
    except ImportError:
        raise RuntimeError("Set REDIS_URL to queue real applications.") from None
    return fakeredis.FakeRedis()


class JobQueue:
    """One FIFO per user, one running application per user, a random gap between submissions."""

    def __init__(self, redis, gap: tuple[float, float] | None = None, per_site: int | None = None):
        self.redis = redis
        self.gap = gap or (
            float(os.environ.get("PACE_MIN_SECONDS", "90")),
            float(os.environ.get("PACE_MAX_SECONDS", "240")),
        )
        self.per_site = per_site or int(os.environ.get("PER_SITE_CONCURRENCY", "2"))

    def push(self, owner: str, task: dict, front: bool = False) -> str:
        task = {**task, "id": uuid4().hex, "owner": owner}
        self.redis.set(f"ap:task:{task['id']}", json.dumps(task), ex=7 * 86400)
        (self.redis.lpush if front else self.redis.rpush)(f"ap:q:{owner}", task["id"])
        not_before = float(self.redis.get(f"ap:next:{owner}") or 0)
        self.redis.zadd("ap:ready", {owner: max(time.time(), not_before)}, nx=True)
        return task["id"]

    def get(self, task_id: str) -> dict | None:
        raw = self.redis.get(f"ap:task:{task_id}")
        return json.loads(raw) if raw else None

    def claim(self, now: float | None = None) -> dict | None:
        now = now or time.time()
        for raw in self.redis.zrangebyscore("ap:ready", "-inf", now):
            owner = raw.decode()
            queue, lock = f"ap:q:{owner}", f"ap:lock:{owner}"
            if not self.redis.set(lock, "claiming", nx=True, ex=LOCK_SECONDS):
                continue
            head = self.redis.lindex(queue, 0)
            task = self.get(head.decode()) if head else None
            if not task:
                if head:
                    self.redis.lpop(queue)
                self.redis.delete(lock)
                self.redis.zrem("ap:ready", owner)
                if self.redis.llen(queue):
                    self.redis.zadd("ap:ready", {owner: now}, nx=True)
                continue
            site = f"ap:site:{task.get('site', '')}"
            self.redis.zremrangebyscore(site, "-inf", now)
            if self.redis.zcard(site) >= self.per_site:
                self.redis.delete(lock)
                continue
            self.redis.lpop(queue)
            self.redis.zadd(site, {task["id"]: now + LOCK_SECONDS})
            self.redis.set(lock, task["id"], ex=LOCK_SECONDS)
            self.redis.zadd("ap:ready", {owner: now})
            self.redis.sadd("ap:running", task["id"])
            return task
        return None

    def running(self) -> list[dict]:
        tasks = []
        for raw in self.redis.smembers("ap:running"):
            task = self.get(raw.decode())
            if task:
                tasks.append(task)
            else:
                self.redis.srem("ap:running", raw)
        return tasks

    def done(self, task: dict, submitted: bool, now: float | None = None):
        now = now or time.time()
        owner = task["owner"]
        if not self.redis.srem("ap:running", task["id"]):
            return
        self.redis.zrem(f"ap:site:{task.get('site', '')}", task["id"])
        ready = now
        if submitted:
            wait = random.uniform(*self.gap)
            ready = now + wait
            self.redis.set(f"ap:next:{owner}", ready, ex=int(wait) + 1)
        if self.redis.llen(f"ap:q:{owner}"):
            self.redis.zadd("ap:ready", {owner: ready})
        else:
            self.redis.zrem("ap:ready", owner)
        if self.redis.get(f"ap:lock:{owner}") == task["id"].encode():
            self.redis.delete(f"ap:lock:{owner}")

    def position(self, owner: str) -> int:
        return self.redis.llen(f"ap:q:{owner}")
