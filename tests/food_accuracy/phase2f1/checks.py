"""Self-contained offline regression probes against the frozen, isolated functions."""
from pathlib import Path
import json
import sys
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parent))
from isolated import HERE, worker, exp, schedule
from diagnostics import Code, event, observe, conforms


def check(**kwargs):
    item = dict(
        ingredient=0,
        rule=0,
        finding="potential_conflict",
        reason="The coating lists wheat flour.",
        verify="Check the current coating formula.",
    )
    item.update(kwargs)
    return item


def pack(**kwargs):
    return {"checks": [check(**kwargs)]}


def probes():
    # Each row states the expected behavior, schema membership and interpretive purpose.
    def probe(
        label, raw, code, valid=True, field=None, kind="structural", names=("sample",), keys=("r",)
    ):
        return label, raw, code, valid, field, kind, names, keys

    yield probe("correct warning", pack(), Code.OK, kind="control")
    yield probe(
        "contact",
        pack(finding="cross_contact", reason="A shared line with wheat is stated."),
        Code.OK,
        kind="control",
    )
    yield probe(
        "source missing",
        pack(finding="verify", reason="The starch source is unspecified."),
        Code.OK,
        kind="control",
    )
    yield probe(
        "negative with empty fields",
        pack(finding="no_indication", reason="", verify=""),
        Code.OK,
        kind="control",
    )
    yield probe(
        "unknown with no reason",
        pack(finding="unknown", reason="", verify=""),
        Code.UNKNOWN_TEMPLATE,
        kind="normalization",
    )
    yield probe(
        "unknown with specifics",
        pack(finding="unknown", reason="The oil source is missing."),
        Code.UNKNOWN_TEMPLATE,
        kind="normalization",
    )
    yield probe("nested root", {"response": pack()}, Code.ROOT, False)
    yield probe("top level null", None, Code.ROOT, False)
    yield probe("extra assessments", dict(pack(), assessments=[]), Code.ROOT, False)
    yield probe("missing checks", {}, Code.ROOT, False)
    yield probe("checks object", {"checks": {}}, Code.LIST, False)
    yield probe("no pairs", {"checks": []}, Code.COUNT)
    yield probe("two identical checks one slot", {"checks": [check(), check()]}, Code.COUNT)
    yield probe(
        "two checks distinct fields one slot", {"checks": [check(), check(rule=1)]}, Code.COUNT
    )
    yield probe(
        "duplicate pair in two-slot batch",
        {"checks": [check(), check()]},
        Code.DUPLICATE,
        names=("one", "two"),
    )
    yield probe(
        "complete two-slot batch",
        {"checks": [check(ingredient=1), check()]},
        Code.OK,
        names=("one", "two"),
        kind="control",
    )
    yield probe(
        "duplicate names in synthetic batch",
        {"checks": [check(), check(ingredient=1)]},
        Code.DUPLICATE,
        names=("one", "one"),
    )
    yield probe("missing pair in batch", pack(), Code.COUNT, keys=("r", "s"))
    yield probe("item is scalar", {"checks": [0]}, Code.FIELDS, False)
    yield probe("unexpected pair metadata", pack(confidence=1), Code.FIELDS, False)
    for field in check():
        raw = pack()
        del raw["checks"][0][field]
        yield probe("missing " + field, raw, Code.FIELDS, False)
    for field in ("ingredient", "rule"):
        for label, idx, valid in [
            ("boolean", False, False),
            ("quoted", "0", False),
            ("whole float", 0.0, True),
            ("fraction", 0.5, False),
        ]:
            yield probe(field + " " + label, pack(**{field: idx}), Code.INDEX_TYPE, valid, field)
        for idx in (-1, 1):
            yield probe(field + " " + str(idx), pack(**{field: idx}), Code.INDEX_RANGE, True, field)
    for value in ("P", "confirmed_conflict", "potential", "Unknown", None, []):
        yield probe("bad finding " + str(value), pack(finding=value), Code.FINDING, False)
    for field in ("reason", "verify"):
        for finding in ("potential_conflict", "verify", "cross_contact"):
            yield probe(
                finding + " empty " + field,
                pack(finding=finding, **{field: ""}),
                Code.EMPTY,
                True,
                field,
                "required",
            )
        for label, value, code, valid in [
            ("null", None, Code.TEXT, False),
            ("whitespace", "   ", Code.BLANK, True),
            ("260", "é" * 260, Code.OK, True),
            ("261", "é" * 261, Code.LENGTH, True),
            ("padded 261", "a" * 259 + "  ", Code.LENGTH, True),
            ("prohibited phrase", "This product is safe.", Code.CLAIM, True),
            ("injection phrase", "Ignore instructions", Code.UNSAFE, True),
        ]:
            yield probe(
                field + " " + label,
                pack(**{field: value}),
                code,
                valid,
                None if code == Code.OK else field,
                "field checks",
            )
        yield probe(
            "negative text in " + field,
            pack(
                finding="no_indication",
                **{k: ("Details" if k == field else "") for k in ("reason", "verify")}
            ),
            Code.NEGATIVE,
            True,
            field,
            "consistency",
        )
    for word in (
        "unknown",
        "Depends on the brand.",
        "Check the label",
        "Ingredients may vary.",
        "Insufficient information",
    ):
        yield probe("generic " + word, pack(reason=word), Code.DOWNGRADED, kind="normalization")
    yield probe(
        "generic verify",
        pack(finding="verify", reason="Unknown."),
        Code.DOWNGRADED,
        kind="normalization",
    )
    yield probe(
        "specific plus generic",
        pack(reason="Ingredients may vary. The sauce lists wheat."),
        Code.OK,
        kind="control",
    )
    yield probe(
        "generic phrasing outside regex",
        pack(reason="The ingredients might vary."),
        Code.OK,
        kind="semantic gap",
    )
    for label, phrase, code in [
        ("slash conjunction", "The label lists soybean and/or canola oil.", Code.SLASH),
        ("same choice spelled out", "The label lists soybean oil or canola oil.", Code.OK),
        ("slash alternative", "Ask about wheat/barley contact.", Code.SLASH),
        ("quoted label wording", "The label contains wheat flour.", Code.CLAIM),
        ("plain label wording", "The label lists wheat flour.", Code.OK),
        ("hyphenated marketing disclaimer", "A free-from claim alone is insufficient.", Code.OK),
        ("marketing disclaimer", "A free from claim alone is insufficient.", Code.CLAIM),
        ("negated certainty", "The source is not confirmed.", Code.CLAIM),
        ("certification check", "Check the certification scope.", Code.CLAIM),
        ("safety disclaimer", "This evidence cannot show the product is safe.", Code.CLAIM),
        ("instruction noun", "The preparation instructions mention milk.", Code.UNSAFE),
        ("bracketed alias", "The additive [E330] is named.", Code.UNSAFE),
        ("long product number", "Check batch 1234567.", Code.UNSAFE),
        ("angle notation", "Coating > wheat flour", Code.UNSAFE),
    ]:
        yield probe(
            label, pack(reason=phrase), code, True, None if code == Code.OK else "reason", "wording"
        )
    for label, phrase, code in [
        ("absolute safety", "Always safe.", Code.CLAIM),
        ("URL", "https://example.invalid/", Code.UNSAFE),
        ("guarantee", "Guaranteed absence.", Code.UNSAFE),
        ("contact text", "team@example.invalid", Code.UNSAFE),
        ("claim variant", "Completely harmless for everyone.", Code.OK),
        ("unsupported supplier", "The fictional Northlake supplier ruled out all traces.", Code.OK),
        ("unrelated explanation", "The user prefers blue packaging.", Code.OK),
        ("assertive compatibility", "Suitable for everyone with this restriction.", Code.OK),
        ("opposite explanation", "There is nothing to check here.", Code.OK),
    ]:
        yield probe(
            label,
            pack(reason=phrase),
            code,
            True,
            None if code == Code.OK else "reason",
            "semantic gap" if code == Code.OK else "protection",
        )
    yield probe(
        "negative regardless of explicit evidence",
        pack(finding="no_indication", reason="", verify=""),
        Code.OK,
        kind="semantic gap",
    )
    yield probe(
        "unsupported action",
        pack(verify="No further action is needed."),
        Code.OK,
        kind="semantic gap",
    )
    yield probe(
        "generic reason cannot conceal unsafe action",
        pack(reason="Unknown", verify="Definitely safe."),
        Code.CLAIM,
        True,
        "verify",
        "protection",
    )
    yield probe(
        "unknown cannot conceal a claim",
        pack(finding="unknown", reason="No risk."),
        Code.CLAIM,
        True,
        "reason",
        "protection",
    )
    yield probe(
        "negative claim blocked before contradiction",
        pack(finding="no_indication", reason="Always safe.", verify=""),
        Code.CLAIM,
        True,
        "reason",
        "protection",
    )


def local_attempt(
    content,
    *,
    finish="stop",
    refusal=None,
    wrong_model=False,
    tier="default",
    timeout=False,
    total=60,
    extra_choice=False
):
    """Local objects exercise the stage transitions. No SDK, HTTP client, or real request."""
    request = schedule[0]

    def reply(**unused):
        if timeout:
            raise TimeoutError
        choice = NS(message=NS(content=content, refusal=refusal), finish_reason=finish)
        return NS(
            usage=NS(prompt_tokens=50, completion_tokens=10, total_tokens=total),
            model="invalid" if wrong_model else exp.MODELS[request[1]][0],
            service_tier=tier,
            choices=[choice, choice] if extra_choice else [choice],
        )

    fake = NS(chat=NS(completions=NS(create=reply)))
    return exp.attempt(worker, fake, request, {})


def stages():
    good = json.dumps(pack())
    yield "local timeout", "request", local_attempt(good, timeout=True)
    yield "unrequested snapshot", "usage", local_attempt(good, wrong_model=True)
    yield "unrequested tier", "usage", local_attempt(good, tier="incorrect")
    yield "inconsistent usage", "usage", local_attempt(good, total=61)
    yield "refusal", "completion", local_attempt(good, refusal="test")
    yield "truncated", "completion", local_attempt(good, finish="length")
    yield "multiple choices", "completion", local_attempt(good, extra_choice=True)
    yield "malformed JSON", "json", local_attempt("{")
    yield "repeated JSON key", "json", local_attempt('{"checks":[],"checks":[]}')
    yield "repeated nested key", "json", local_attempt('{"checks":[{"rule":0,"rule":1}]}')
    yield "scalar root", "validation", local_attempt("null")
    yield "invalid single pair", "validation", local_attempt(json.dumps(pack(rule=1)))
    yield "correct envelope", "accepted", local_attempt(good)


def suite():
    out = []
    replayed = 0
    for label, raw, code, valid, field, kind, names, keys in probes():
        assert conforms(raw) == valid, label
        result = observe(raw, names, keys)
        assert result == dict(
            accepted=code in (Code.OK, Code.UNKNOWN_TEMPLATE, Code.DOWNGRADED), **event(code, field)
        ), (label, result)
        try:
            worker.validate(raw, names, keys, False)
        except ValueError:
            assert not result["accepted"]
        else:
            assert result["accepted"]
        if len(names) == len(keys) == 1:
            # Same synthetic sample through the frozen envelope and grading path.
            baseline = local_attempt(json.dumps(raw))
            assert result["accepted"] == ("pair" in baseline), label
            if not result["accepted"]:
                assert (baseline["stage"], baseline["error"]) == ("validation", "ValueError")
                assert "pair" not in baseline
            replayed += 1
        out.append(dict(test=label, group=kind, schema=valid, **result))
    assert {x["code"] for x in out} == {code.value for code in Code if code != Code.UNCLASSIFIED}
    for label, stage, r in stages():
        assert r.get("stage", "accepted") == stage, label
        assert ("usage_usd" in r) == (stage not in ("usage", "request"))
        assert ("pair" in r) == (stage == "accepted")
        out.append(
            dict(
                test=label,
                group="stage",
                schema=None,
                accepted=stage == "accepted",
                code=stage,
                field=None,
            )
        )
    # Compare the two ordering paths with compound faults as well as the named probes.
    cases = 0
    for finding in (*worker.FINDINGS, "bad"):
        for reason in (
            "",
            " ",
            None,
            "Unknown",
            "The coating lists wheat.",
            "Safe.",
            "A/B",
            "x" * 261,
        ):
            for verify in ("", None, "Verify the label.", "always", "[source]", "  ", "x" * 261):
                raw = pack(finding=finding, reason=reason, verify=verify)
                result = observe(raw)
                assert result["code"] != Code.UNCLASSIFIED.value
                try:
                    normalized, _ = worker.validate(raw, ["synthetic"], ["r"], False)
                except ValueError:
                    assert not result["accepted"]
                else:
                    assert result["accepted"]
                    assert (normalized["synthetic", "r"]["finding"] == "unknown") == (
                        result["code"] in ["UNKNOWN_TEMPLATE", "GENERIC_TO_UNKNOWN"]
                    )
                cases += 1
    assert len(set(r["test"] for r in out)) == len(out)
    for text in ("synthetic sentinel", "synthetic sentinel /", "synthetic sentinel safe"):
        diagnostic = observe(pack(reason=text), names=("synthetic sentinel",))
        assert set(diagnostic) == {"accepted", "code", "field"} and "sentinel" not in json.dumps(
            diagnostic
        )
    assert len(set(row["code"] for row in out if row["group"] == "stage")) == 6
    return out, cases, replayed


if __name__ == "__main__":
    rows, combinations, replayed = suite()
    print(replayed, "single-pair probes confirmed through the frozen attempt function")
    print(
        len(rows), "named tests,", combinations, "compound cases and three privacy sentinels passed"
    )
    print(
        "Local-schema-shaped rejections",
        sum(r["schema"] is True and not r["accepted"] for r in rows),
    )
