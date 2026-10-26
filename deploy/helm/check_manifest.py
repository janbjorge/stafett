"""Fail if the chart's defaults drift from examples/kubernetes/stafett-worker.yaml.

Reads `helm template stafett-worker deploy/helm/stafett-worker
--set secret.existingSecret=stafett-worker` on stdin. Object labels, Helm's
own pod labels, and fields the plain manifest leaves at their Kubernetes
defaults are dropped before the comparison.
"""

import sys
from pathlib import Path

import yaml

MANIFEST = Path(__file__).parents[2] / "examples/kubernetes/stafett-worker.yaml"
HELM_LABELS = {
    "app.kubernetes.io/instance",
    "app.kubernetes.io/version",
    "app.kubernetes.io/managed-by",
    "helm.sh/chart",
}
DEFAULTS = {"imagePullPolicy": "IfNotPresent", "type": "ClusterIP"}


def normalise(node: object) -> object:
    if isinstance(node, dict):
        kept = {
            key: normalise(value)
            for key, value in node.items()
            if key not in HELM_LABELS and DEFAULTS.get(key) != value
        }
        return {key: value for key, value in kept.items() if value != {}}
    if isinstance(node, list):
        return [normalise(item) for item in node]
    return node


def by_name(documents: list[object]) -> dict[tuple[str, str], object]:
    objects = {}
    for doc in documents:
        if isinstance(doc, dict):
            # The chart labels its objects; selectors and pod labels still count.
            doc["metadata"].pop("labels", None)
            objects[doc["kind"], doc["metadata"]["name"]] = normalise(doc)
    return objects


def main() -> int:
    chart = by_name(list(yaml.safe_load_all(sys.stdin)))
    manifest = by_name(list(yaml.safe_load_all(MANIFEST.read_text())))
    if chart == manifest:
        return 0
    for key in sorted(chart.keys() | manifest.keys()):
        if chart.get(key) != manifest.get(key):
            print(f"{key[0]}/{key[1]} differs between the chart and {MANIFEST.name}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
