"""PubGrub conflict proof formatter (human-readable derivation) & interactive Proof DAG builder."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Set, Tuple

from .models import CauseKind, Incompatibility, Term


def _describe_external(inc: Incompatibility) -> str:
    """Render a single external (leaf) incompatibility in plain English."""
    c = inc.cause
    if c.kind == CauseKind.ROOT:
        return f"root project {c.package} is required"
    if c.kind == CauseKind.DEPENDENCY:
        if len(inc.terms) == 2:
            pos = next((t for t in inc.terms if t.positive), None)
            neg = next((t for t in inc.terms if not t.positive), None)
            if pos and neg:
                return f"{pos.pretty()} depends on {neg.package} {neg.constraint.pretty()}"
        return c.detail or inc.summary()
    if c.kind == CauseKind.NO_VERSIONS:
        if inc.terms:
            t = inc.terms[0]
            return f"no available versions of {t.package} match {t.constraint.pretty()}"
        return c.detail
    if c.kind == CauseKind.YANKED:
        if inc.terms:
            t = inc.terms[0]
            yv = ", ".join(c.yanked_versions)
            return (
                f"all versions of {t.package} matching {t.constraint.pretty()} "
                f"are yanked ({yv})"
            )
        return c.detail
    if c.kind == CauseKind.PACKAGE_NOT_FOUND:
        return f"package '{c.package}' does not exist in the registry"
    return c.detail or inc.summary()


def _describe_derived(inc: Incompatibility, root_name: str) -> str:
    """Render a derived (conflict-resolved) incompatibility as a clear conclusion."""
    if inc.is_failure(root_name):
        return f"version solving failed for {root_name}"

    if len(inc.terms) == 1:
        t = inc.terms[0]
        if t.positive:
            return f"{t.pretty()} is forbidden"
        return f"{t.package} {t.constraint.pretty()} is required"

    if len(inc.terms) == 2:
        t1, t2 = inc.terms
        if t1.positive and not t2.positive:
            return f"{t1.pretty()} requires {t2.package} {t2.constraint.pretty()}"
        if t2.positive and not t1.positive:
            return f"{t2.pretty()} requires {t1.package} {t1.constraint.pretty()}"
        if t1.positive and t2.positive:
            return f"{t1.pretty()} is incompatible with {t2.pretty()}"

    return inc.summary()


def format_proof_text(root_failure: Incompatibility, root_name: str) -> str:
    """Format a PubGrub UNSAT proof tree into numbered, human-readable derivation steps."""
    # Count how many times each derived incompatibility is referenced in the proof DAG
    ref_count: Dict[int, int] = {}

    def count_refs(inc: Incompatibility) -> None:
        ref_count[inc.id] = ref_count.get(inc.id, 0) + 1
        if ref_count[inc.id] == 1 and inc.cause.kind == CauseKind.CONFLICT:
            assert inc.cause.incompat1 is not None and inc.cause.incompat2 is not None
            count_refs(inc.cause.incompat1)
            count_refs(inc.cause.incompat2)

    count_refs(root_failure)

    lines: List[str] = []
    line_numbers: Dict[int, int] = {}
    emitted: Set[int] = set()

    def write_line(text: str, inc_id: Optional[int] = None, assign_number: bool = False) -> None:
        if assign_number and inc_id is not None:
            num = len(line_numbers) + 1
            line_numbers[inc_id] = num
            lines.append(f"({num}) {text}")
        else:
            lines.append(f"    {text}")

    def ref_str(inc: Incompatibility) -> str:
        if inc.id in line_numbers:
            return f"({line_numbers[inc.id]})"
        if inc.is_external():
            return _describe_external(inc)
        return _describe_derived(inc, root_name)

    def emit(inc: Incompatibility, is_top: bool = False) -> None:
        if inc.id in emitted:
            return
        emitted.add(inc.id)

        if inc.is_external():
            desc = _describe_external(inc)
            if is_top:
                write_line(f"Because {desc}, version solving failed for {root_name}.")
            return

        c1 = inc.cause.incompat1
        c2 = inc.cause.incompat2
        assert c1 is not None and c2 is not None

        # Emit derived children first (post-order traversal)
        if not c1.is_external() and c1.id not in emitted:
            emit(c1, is_top=False)
        if not c2.is_external() and c2.id not in emitted:
            emit(c2, is_top=False)

        # Build concise explanation combining c1 and c2
        p1 = _describe_external(c1) if c1.is_external() else _describe_derived(c1, root_name)
        p2 = _describe_external(c2) if c2.is_external() else _describe_derived(c2, root_name)
        tag1 = f" ({line_numbers[c1.id]})" if c1.id in line_numbers else ""
        tag2 = f" ({line_numbers[c2.id]})" if c2.id in line_numbers else ""
        conclusion = _describe_derived(inc, root_name)

        needs_number = (not is_top) and (ref_count.get(inc.id, 0) > 1 or not inc.is_failure(root_name))
        if is_top:
            write_line(
                f"And because {p1}{tag1} and {p2}{tag2}, {conclusion}.",
                inc_id=inc.id,
                assign_number=False,
            )
        else:
            write_line(
                f"Because {p1}{tag1} and {p2}{tag2}, {conclusion}.",
                inc_id=inc.id,
                assign_number=needs_number,
            )

    emit(root_failure, is_top=True)
    return "\n".join(lines)


def build_proof_graph(root_failure: Incompatibility, root_name: str) -> Dict[str, Any]:
    """Build a structured Proof DAG (nodes, edges, layers, external core) for SVG visualization."""
    nodes: Dict[int, Dict[str, Any]] = {}
    edges: List[Dict[str, Any]] = []
    seen_edges: Set[Tuple[int, int]] = set()
    depths: Dict[int, int] = {}

    def visit(inc: Incompatibility) -> int:
        if inc.id in depths:
            return depths[inc.id]

        if inc.is_external():
            depth = 0
            node_type = "external"
            label = _describe_external(inc)
        else:
            c1 = inc.cause.incompat1
            c2 = inc.cause.incompat2
            assert c1 is not None and c2 is not None
            d1 = visit(c1)
            d2 = visit(c2)
            depth = max(d1, d2) + 1
            node_type = "failure" if inc.is_failure(root_name) else "derived"
            label = _describe_derived(inc, root_name)

            for child in (c1, c2):
                edge_key = (child.id, inc.id)
                if edge_key not in seen_edges:
                    seen_edges.add(edge_key)
                    edges.append(
                        {
                            "from": child.id,
                            "to": inc.id,
                            "resolved_on": inc.cause.package or "",
                        }
                    )

        depths[inc.id] = depth
        nodes[inc.id] = {
            "id": inc.id,
            "type": node_type,
            "cause_kind": inc.cause.kind.value,
            "package": inc.cause.package,
            "dep_package": inc.cause.dep_package,
            "yanked_versions": list(inc.cause.yanked_versions),
            "label": label,
            "summary": inc.summary(),
            "depth": depth,
            "terms": [
                {
                    "package": t.package,
                    "constraint": t.constraint.pretty(),
                    "positive": t.positive,
                    "text": t.pretty(),
                }
                for t in inc.terms
            ],
        }
        return depth

    max_depth = visit(root_failure)
    external_causes = [n for n in nodes.values() if n["type"] == "external"]
    derived_clauses = [n for n in nodes.values() if n["type"] != "external"]

    return {
        "root_id": root_failure.id,
        "max_depth": max_depth,
        "node_count": len(nodes),
        "external_count": len(external_causes),
        "derived_count": len(derived_clauses),
        "nodes": sorted(nodes.values(), key=lambda n: (n["depth"], n["id"])),
        "edges": edges,
        "text": format_proof_text(root_failure, root_name),
        "involved_packages": sorted(
            {
                t["package"]
                for n in nodes.values()
                for t in n["terms"]
                if t["package"] != root_name
            }
        ),
    }


def extract_external_core(root_failure: Incompatibility) -> List[Incompatibility]:
    """Return all unique external (leaf) incompatibilities participating in the UNSAT proof."""
    visited: Set[int] = set()
    leaves: List[Incompatibility] = []

    def walk(inc: Incompatibility) -> None:
        if inc.id in visited:
            return
        visited.add(inc.id)
        if inc.is_external():
            leaves.append(inc)
        else:
            if inc.cause.incompat1 is not None:
                walk(inc.cause.incompat1)
            if inc.cause.incompat2 is not None:
                walk(inc.cause.incompat2)

    walk(root_failure)
    return leaves
