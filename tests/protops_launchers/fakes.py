"""A fake Docker client for the launcher tests: containers that run, get stopped, killed and listed."""

from docker.errors import NotFound


class FakeContainer:
    def __init__(self, name, log=b"", status="running"):
        self.name, self._log, self.stopped, self.removed, self.status = name, log, False, False, status
        self.killed = False

    def reload(self):
        pass

    def logs(self, tail=None):
        return self._log

    def stop(self, timeout=None):
        self.stopped = True

    def remove(self, force=False):
        self.removed = True

    def kill(self):
        self.killed, self.status = True, "exited"


class FakeDocker:
    def __init__(self, networks=("protops",), finished=()):
        self.known_networks, self.created_networks, self.runs = set(networks), [], []
        self.finished = list(finished)
        self.by_name = {}
        self.containers, self.networks = self, self

    def get(self, name):  # containers.get and networks.get
        if name in self.by_name and not self.by_name[name].removed:
            return self.by_name[name]
        if name in self.known_networks:
            return name
        raise NotFound(name)

    def create(self, name, driver):
        self.created_networks.append(name)

    def list(self, all, filters):
        if "name" in filters:   # a job's nodes
            return [c for c in self.by_name.values() if filters["name"] in c.name and not c.removed]
        assert filters == {"label": "protops.role=runner", "status": "exited"}
        return self.finished

    def run(self, image, command, detach, **options):
        self.runs.append((image, command, options))
        self.by_name[options["name"]] = FakeContainer(options["name"], log=b"boot\nno route to db\n")


class FakeSkyClient:
    """A SkyPilot that rents nothing: records launched jobs, keeps their status, and lets a test end or fail them."""

    def __init__(self):
        self.jobs: dict[str, dict] = {}
        self.fail_with: Exception | None = None

    def launch(self, spec):
        if self.fail_with:
            raise self.fail_with
        self.jobs[spec.name] = {"spec": spec, "status": "RUNNING", "log": ["boot", "runner started"], "cancelled": False}

    def status(self, name):
        return self.jobs[name]["status"] if name in self.jobs else None

    def cancel(self, name):
        if name not in self.jobs:
            return False
        self.jobs[name].update(status="CANCELLED", cancelled=True)
        return True

    def job_names(self, prefix):
        return [n for n, job in self.jobs.items() if n.startswith(prefix) and job["status"] in ("PENDING", "STARTING", "RUNNING", "RECOVERING")]

    def logs(self, name, tail=50):
        return self.jobs[name]["log"][-tail:] if name in self.jobs else []

    def node_address(self, name, rank):
        return f"203.0.113.{10 + rank}" if name in self.jobs or name.startswith("protops-") else None

    def end(self, name, status="SUCCEEDED", log=None):
        self.jobs[name]["status"] = status
        if log is not None:
            self.jobs[name]["log"] = log
