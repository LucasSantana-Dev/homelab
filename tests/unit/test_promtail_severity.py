"""Exercise the checked-in Docker severity stages on synthetic log envelopes.

This models only the stages used to extract container_name and level; Promtail
itself is not required by the Python unit suite.
"""

import json
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]


def severity_labels(tag, message):
    config = yaml.safe_load((ROOT / "config/promtail/promtail-config.yaml").read_text())
    scrape = next(c for c in config["scrape_configs"] if c["job_name"] == "docker")
    envelope = json.dumps(
        {
            "log": message + "\n",
            "stream": "stdout",
            "time": "2026-01-01T00:00:00.000000000Z",
            "attrs": {"tag": tag} if tag is not None else {},
        }
    )
    labels = dict(scrape["static_configs"][0]["labels"])
    extracted = {}

    def run(stages):
        for stage in stages:
            if "json" in stage:
                spec = stage["json"]
                data = (
                    extracted.get(spec["source"], {})
                    if "source" in spec
                    else json.loads(envelope)
                )
                if data is not None:
                    for key, source in spec["expressions"].items():
                        extracted[key] = data.get(source or key)
            elif "regex" in stage:
                spec = stage["regex"]
                value = extracted.get(spec["source"])
                if value is not None:
                    match = re.search(spec["expression"], value)
                    if match:
                        extracted.update(match.groupdict())
            elif "template" in stage:
                spec = stage["template"]
                pattern, replacement = re.fullmatch(
                    r'{{ regexReplaceAll "([^"]+)" "?.Value"? "([^"]*)" }}',
                    spec["template"],
                ).groups()
                value = extracted.get(spec["source"])
                if value is not None:
                    extracted[spec["source"]] = re.sub(pattern, replacement, value)
            elif "labels" in stage:
                for label, source in stage["labels"].items():
                    value = extracted.get(source or label)
                    if value is not None:
                        labels[label] = value
            elif "match" in stage:
                spec = stage["match"]
                # This subset covers the checked-in label-only selectors.
                terms = spec["selector"].strip("{}").split(",")
                matches = []
                for term in terms:
                    label, op, pattern = re.fullmatch(
                        r'\s*(\w+)\s*(=~|!~|=)\s*"([^"]*)"\s*', term
                    ).groups()
                    value = labels.get(label, "")
                    if op == "=":
                        matches.append(value == pattern)
                    else:
                        match = re.fullmatch(pattern, value) is not None
                        matches.append(match if op == "=~" else not match)
                if all(matches):
                    run(spec["stages"])
            else:
                assert set(stage) <= {"timestamp", "output", "drop"}

    run(scrape["pipeline_stages"])
    return labels


@pytest.mark.parametrize(
    ("tag", "message", "level"),
    [
        ("lucky-bot", "[INFO] Playing TERRORE", "INFO"),
        ("lucky-bot", '[INFO] {"message":"Playing TERRORE"}', "INFO"),
        ("lucky-backend", "[WARN] upstream replied ERROR", "WARN"),
        ("lucky-bot-2", "[INFO] \x1b[34mPlaying TERRORE\x1b[39m", "INFO"),
        ("lucky-backend-run-abcdef", "[DEBUG] received ERROR", "DEBUG"),
        ("lucky-bot", "[ERROR] database failed", "ERROR"),
        ("lucky-bot", "unprefixed ERROR from subprocess", None),
        ("lucky-bot", "[NOT_A_LEVEL] INFO", None),
        ("lucky-bot", "[INFO] ordinary playback", "INFO"),
        ("other-service", "upstream replied ERROR", "ERROR"),
        ("lucky-nginx", "upstream replied ERROR", "ERROR"),
        (None, "upstream replied WARN", "WARN"),
    ],
)
def test_docker_severity(tag, message, level):
    labels = severity_labels(tag, message)
    assert labels.get("level") == level
    assert labels["stream"] == "stdout"
    if tag == "lucky-backend-run-abcdef":
        assert labels["container_name"] == "lucky-backend"
