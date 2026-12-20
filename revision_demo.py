"""Run a local revision exercise with synthetic data and a disposable database."""

from pathlib import Path
from tempfile import TemporaryDirectory

from revisions import RevisionStore

RECEIPT = "A receipt is required for returns."
DEADLINE = "The return window is 30 days from delivery."
PROBES = {"deadline": DEADLINE, "receipt": "You need a receipt for returns."}


def prepare(store, days):
    policy = f"The return window is {days} days from delivery. {RECEIPT}"
    start = policy.index(RECEIPT)
    fact = dict(id="receipt", text=RECEIPT, start=start, end=start + len(RECEIPT))
    revision = store.create(policy, facts=[fact], checklists={"returns": ["receipt"]},
                            equivalents={PROBES["receipt"]: "receipt"})
    report = store.compare(revision, PROBES)
    print(f"Draft {days} days, receipt [{start},{fact['end']})")
    for item in report["rows"]:
        if item["changed"] and item["checklist"] is None:
            print(" ", item["probe"], item["before"], "->", item["after"])
    # Synthetic demo only. A real approver must inspect the report first.
    store.approve(revision, report["report_id"], actor="demo-approver")
    return revision, report["base_seq"]


def show(store):
    result = store.check(DEADLINE, draft_revision="example-1", checklist="returns")
    print("Activation", result["activation_sequence"], result["result"]["claims"][0]["verdict"],
          "missing", result["result"]["missing_fact_ids"])
    return result["activation_sequence"]


def main():
    with TemporaryDirectory() as folder:
        store = RevisionStore(Path(folder) / "demo.sqlite3", "demo", "returns")
        first, seq = prepare(store, 30)
        store.activate(first, expected_seq=seq, actor="demo-owner")
        show(store)
        second, seq = prepare(store, 120)
        store.activate(second, expected_seq=seq, actor="demo-owner")
        seq = show(store)
        store.activate(first, expected_seq=seq, actor="demo-owner", rollback=True)
        show(store)


if __name__ == "__main__":
    main()
