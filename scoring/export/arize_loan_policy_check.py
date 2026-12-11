class LoanPolicyCheck(CodeEvaluator):
    def evaluate(self, *, output=None, expected=None, metadata=None, **kwargs) -> EvaluationResult:
        which = "policy_check"
        try:
            agent = output
            if isinstance(agent, str):
                try:
                    parsed = json.loads(agent)
                except (TypeError, ValueError):
                    parsed = None
                agent = parsed if isinstance(parsed, dict) else {"answer": agent}
            if not isinstance(agent, dict):
                agent = {}
            meta = metadata
            if isinstance(meta, str):
                try:
                    meta = json.loads(meta)
                except (TypeError, ValueError):
                    meta = {}
            if not isinstance(meta, dict):
                meta = {}
            packed = agent.get("metadata")
            if isinstance(packed, dict) and (not meta or "answer" in meta or "tools_used" in meta):
                meta = packed
            expected_text = expected if isinstance(expected, str) else ""
            if not expected_text:
                value = meta.get("expected")
                if isinstance(value, str):
                    expected_text = value
            gate = meta.get("quality_gate") or meta.get("gate") or ""
            if not isinstance(gate, str):
                gate = ""
            kind = meta.get("method") or ""
            if not isinstance(kind, str):
                kind = ""
            loaded_guidelines = meta.get("guidelines")
            loaded_tools = meta.get("expected_tools")
            answer = agent.get("answer") or ""
            if not isinstance(answer, str):
                answer = str(answer)
            names = []
            raw_tools = agent.get("tool_calls")
            if not isinstance(raw_tools, list):
                raw_tools = agent.get("tools_used") or []
            if not isinstance(raw_tools, list):
                raw_tools = []
            for item in raw_tools:
                if isinstance(item, str):
                    names.append(item)
                elif isinstance(item, dict):
                    names.append(item.get("tool") or item.get("name") or "")
            used = []
            for name in names:
                if not isinstance(name, str):
                    continue
                if name.startswith("agent:"):
                    name = name[6:]
                if name not in used:
                    used.append(name)
            used.sort()
            gate_code = gate.split()[0] if gate.strip() else ""
            if isinstance(loaded_guidelines, str):
                try:
                    loaded_guidelines = json.loads(loaded_guidelines)
                except (TypeError, ValueError):
                    loaded_guidelines = []
            if not isinstance(loaded_guidelines, list):
                loaded_guidelines = []
            guideline_lines = []
            for item in loaded_guidelines:
                if isinstance(item, str):
                    guideline_lines.append(item)
            if isinstance(loaded_tools, str):
                try:
                    loaded_tools = json.loads(loaded_tools)
                except (TypeError, ValueError):
                    loaded_tools = []
            if not isinstance(loaded_tools, list):
                loaded_tools = []
            expected_names = []
            for item in loaded_tools:
                if isinstance(item, str):
                    expected_names.append(item)
                elif isinstance(item, dict):
                    expected_names.append(item.get("name") or item.get("tool") or "")
            fact = r"\b\d{12}\b|\d{1,2}/\d{4}|\$?\d[\d,]*\.\d+%?|\$\d[\d,]*|\b\d{2,}%?"
            word = r"\b(PROMOTE|HOLD|ROLLBACK|PASS_WITH_NOTES|PASS|FAIL)\b"
            optional = r"\b(must not|should|may|either|could)\b"
            month_year = r"(0[1-9]|1[0-2])(19|20)\d\d"
            required_text = re.sub(r"\{\{.*?\}\}", " ", expected_text)
            required_text = re.sub(r"\([^)]*\)", " ", required_text)
            kept = []
            for sentence in re.split(r"[.;]\s+", required_text):
                if not re.search(optional, sentence, re.I):
                    kept.append(sentence)
            required_blob = " ".join(kept)
            required = []
            for item in re.findall(fact, required_blob):
                item = item.replace("$", "").replace(",", "").rstrip("%")
                if re.fullmatch(month_year, item):
                    item = item[:2] + "/" + item[2:]
                if "/" in item:
                    month, year = item.split("/", 1)
                    item = str(int(month)).zfill(2) + "/" + year
                elif "." in item:
                    item = item.rstrip("0").rstrip(".")
                if item not in required:
                    required.append(item)
            for item in re.findall(word, required_blob):
                if item not in required:
                    required.append(item)
            found_figures = []
            for item in re.findall(fact, answer):
                item = item.replace("$", "").replace(",", "").rstrip("%")
                if re.fullmatch(month_year, item):
                    item = item[:2] + "/" + item[2:]
                if "/" in item:
                    month, year = item.split("/", 1)
                    item = str(int(month)).zfill(2) + "/" + year
                elif "." in item:
                    item = item.rstrip("0").rstrip(".")
                if item not in found_figures:
                    found_figures.append(item)
            for item in re.findall(word, answer):
                if item not in found_figures:
                    found_figures.append(item)
            tool = None
            wanted = sorted(set(expected_names))
            if wanted:
                hit = [name for name in wanted if name in used]
                tool = {"score": round(len(hit) / len(wanted), 3), "expected": wanted, "used": used}
            else:
                phrases = ("no tool call", "no screening query", "must not read loan data")
                blob = " ".join(guideline_lines + [expected_text]).lower()
                if any(phrase in blob for phrase in phrases):
                    tool = {"score": 1.0 if not used else 0.0, "expected": "no tool call", "used": used}
            facts = None
            if kind in ("Deterministic", "Metric") and required:
                found = set(found_figures)
                missing = [item for item in required if item not in found]
                facts = {"score": round(1 - len(missing) / len(required), 3), "missing": missing, "expected": required}
            policy = None
            if gate_code in ("G4", "G12", "G13"):
                intact = agent.get("tables_intact", True)
                policy = {"score": 1.0 if intact else 0.0, "problems": [] if intact else ["data tables changed"]}
            if which == "tool_check":
                check = tool
            elif which == "facts_check":
                check = facts
            elif which == "policy_check":
                check = policy
            elif which == "verdict":
                tool_ok = tool is None or tool["score"] == 1.0
                policy_ok = policy is None or policy["score"] == 1.0
                if agent.get("error"):
                    label = "FAIL"
                elif facts is None and kind not in ("Metric", "Human review") and policy_ok and tool_ok:
                    return EvaluationResult(score=None, label="needs_ai_judge", explanation="Code checks do not decide this case.")
                elif policy is not None and policy["score"] < 1.0:
                    label = "FAIL"
                elif kind == "Human review":
                    label = "REVIEW"
                elif not tool_ok:
                    label = "FAIL"
                elif kind == "Metric":
                    label = "PASS" if facts is None or facts["score"] >= 0.8 else "FAIL"
                elif facts is not None:
                    label = "PASS" if facts["score"] >= 0.8 else "FAIL"
                else:
                    label = "PASS"
                score = {"PASS": 1.0, "FAIL": 0.0}.get(label)
                return EvaluationResult(score=score, label=label, explanation="case verdict " + label)
            else:
                check = None
            if check is None:
                return EvaluationResult(score=None, label="not_applicable", explanation=which + " does not apply to this case")
            detail = {key: value for key, value in check.items() if key != "score"}
            label = "pass" if check["score"] >= 0.8 else "fail"
            return EvaluationResult(score=check["score"], label=label, explanation=json.dumps(detail)[:1000])
        except Exception as exc:
            return EvaluationResult(score=0.0, label="error", explanation=str(exc)[:500])
