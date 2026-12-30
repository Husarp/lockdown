"""Stand-ins for blocker.wfp in tests: an in-memory filter store and program ids, with no real filter.

tests/conftest.py sets a FakeWfp for all tests without the `elevated` mark. Tests that inspect the store make their
own (test_site_network_reconciliation.NativeFirewall is this class).
Defines: REAL_APP_ID, program_id(), FakeWfp."""
from blocker import firewall, wfp

REAL_APP_ID = wfp.app_id


def program_id(path):
    """A WFP-style program id for tests: the lower-case path behind a test device name."""
    return "\\device\\test\\" + path.casefold().replace(":", "")


class FakeWfp:
    """The engine firewall.py talks to, kept in memory: sets by name, the add and delete commands, failures."""

    def __init__(self, monkeypatch):
        self.sets = {}         # casefolded name -> wfp.FilterSet
        self.commands = []     # ("add" | "delete", casefolded name), in order
        self.fail = set()      # commands that fail and leave the store as it was
        self.losses = 0        # sessions lost (lose())
        monkeypatch.setattr(firewall, "_engine", lambda: self)
        monkeypatch.setattr(wfp, "app_id", program_id)

    @property
    def rules(self):
        return self.sets

    def install(self, name, specs, identity, description=""):
        key = name.casefold()
        self.commands.append(("add", key))
        if ("add", key) in self.fail:
            return False
        self.sets[key] = wfp.FilterSet(name, {"set": name, **identity}, frozenset(specs))
        return True

    def uninstall(self, name):
        key = name.casefold()
        if key not in self.sets:
            return True
        self.commands.append(("delete", key))
        if ("delete", key) in self.fail:
            return False
        del self.sets[key]
        return True

    def inventory(self):
        return {found.name: found for found in self.sets.values()}

    def lose(self):
        """The session is lost, as when the filtering engine restarts: every set goes with it."""
        self.sets.clear()
        self.losses += 1

    def values(self, name, field):
        """Every value of one condition field in the set called `name`."""
        return {value for spec in self.sets[name.casefold()].specs for f, value in spec.conditions if f == field}

    def tamper(self, name, field, value):
        """Set one condition field of every filter in a set to `value`, as another admin program could."""
        found = self.sets[name.casefold()]
        specs = frozenset(wfp.FilterSpec(s.layer, s.action, s.weight,
                                         frozenset((f, value if f == field else v) for f, v in s.conditions))
                          for s in found.specs)
        self.sets[name.casefold()] = wfp.FilterSet(found.name, found.identity, specs)
