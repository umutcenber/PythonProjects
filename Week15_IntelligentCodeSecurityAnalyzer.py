
"""
WEEK 15 — AEGIS
Intelligent Python Code Security Analyzer

Install:
    pip install

Scan a project:
    python Week15_IntelligentCodeSecurityAnalyzer.py scan ./my_project

Scan one file:
    python Week15_IntelligentCodeSecurityAnalyzer.py scan app.py

Generate JSON:
    python Week15_IntelligentCodeSecurityAnalyzer.py scan ./my_project --format json

Generate HTML:
    python Week15_IntelligentCodeSecurityAnalyzer.py scan ./my_project --format html

This is a static-analysis learning project, not a replacement
for professional security auditing.
"""

import argparse
import ast
import json
import re
import sys
import hashlib
from collections import defaultdict, Counter
from dataclasses import dataclass, asdict
from pathlib import Path
from datetime import datetime, timezone

# ============================================================
# CONFIGURATION
# ============================================================

SEVERITY_WEIGHTS = {
    "CRITICAL": 25,
    "HIGH": 15,
    "MEDIUM": 8,
    "LOW": 3,
    "INFO": 0,
}

IGNORED_DIRECTORIES = {
    ".git",
    ".venv",
    "venv",
    "__pycache__",
    "node_modules",
    "dist",
    "build",
    ".idea",
    ".pytest_cache",
}

MAX_FILE_SIZE = 2 * 1024 * 1024

SECRET_PATTERNS = [
    (
        "Hardcoded AWS access key",
        re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
        "CRITICAL",
    ),
    (
        "Potential private key",
        re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
        "CRITICAL",
    ),
    (
        "Hardcoded password assignment",
        re.compile(
            r"""(?i)\b(password|passwd|secret)\s*=\s*["'][^"']{4,}["']"""
        ),
        "HIGH",
    ),
    (
        "Hardcoded API token",
        re.compile(
            r"""(?i)\b(api_key|access_token|auth_token)\s*=\s*["'][^"']{8,}["']"""
        ),
        "HIGH",
    ),
]

DANGEROUS_CALLS = {
    "eval": ("Dynamic code execution using eval()", "HIGH"),
    "exec": ("Dynamic code execution using exec()", "HIGH"),
    "pickle.loads": ("Unsafe deserialization using pickle.loads()", "HIGH"),
    "marshal.loads": ("Unsafe deserialization using marshal.loads()", "HIGH"),
    "os.system": ("Shell command execution using os.system()", "HIGH"),
    "subprocess.call": ("Subprocess invocation requiring review", "MEDIUM"),
    "subprocess.run": ("Subprocess invocation requiring review", "MEDIUM"),
    "subprocess.Popen": ("Subprocess invocation requiring review", "MEDIUM"),
    "input": ("User input requires validation", "INFO"),
}

SECURITY_RULES = {
    "S001": "Potential hardcoded credential",
    "S002": "Dangerous dynamic execution",
    "S003": "Potentially unsafe deserialization",
    "S004": "Potential command execution",
    "S005": "Weak cryptographic algorithm",
    "S006": "Insecure TLS configuration",
    "S007": "Potential SQL injection pattern",
    "S008": "Insecure temporary file usage",
}

# ============================================================
# DATA MODELS
# ============================================================

@dataclass
class Finding:
    rule_id: str
    title: str
    severity: str
    file: str
    line: int
    description: str
    recommendation: str

@dataclass
class FileMetrics:
    file: str
    lines: int
    functions: int
    classes: int
    imports: int
    complexity: int
    maintainability: float
    sha256: str

# ============================================================
# UTILITIES
# ============================================================

def sha256_file(path):
    digest = hashlib.sha256()

    with open(path, "rb") as file:
        for chunk in iter(lambda: file.read(65536), b""):
            digest.update(chunk)

    return digest.hexdigest()

def normalize_path(path):
    return str(path).replace("\\", "/")

def dotted_name(node):
    if isinstance(node, ast.Name):
        return node.id

    if isinstance(node, ast.Attribute):
        parent = dotted_name(node.value)

        if parent:
            return parent + "." + node.attr

    return None

# ============================================================
# COMPLEXITY ANALYZER
# ============================================================

class ComplexityAnalyzer(ast.NodeVisitor):

    def __init__(self):
        self.complexity = 1
        self.functions = 0
        self.classes = 0

    def visit_FunctionDef(self, node):
        self.functions += 1
        self.generic_visit(node)

    def visit_AsyncFunctionDef(self, node):
        self.functions += 1
        self.generic_visit(node)

    def visit_ClassDef(self, node):
        self.classes += 1
        self.generic_visit(node)

    def visit_If(self, node):
        self.complexity += 1
        self.generic_visit(node)

    def visit_For(self, node):
        self.complexity += 1
        self.generic_visit(node)

    def visit_AsyncFor(self, node):
        self.complexity += 1
        self.generic_visit(node)

    def visit_While(self, node):
        self.complexity += 1
        self.generic_visit(node)

    def visit_ExceptHandler(self, node):
        self.complexity += 1
        self.generic_visit(node)

    def visit_With(self, node):
        self.generic_visit(node)

    def visit_AsyncWith(self, node):
        self.generic_visit(node)

    def visit_Assert(self, node):
        self.complexity += 1
        self.generic_visit(node)

    def visit_BoolOp(self, node):
        self.complexity += max(0, len(node.values) - 1)
        self.generic_visit(node)

    def visit_IfExp(self, node):
        self.complexity += 1
        self.generic_visit(node)

    def visit_Match(self, node):
        self.complexity += len(node.cases)
        self.generic_visit(node)

# ============================================================
# SECURITY AST ANALYZER
# ============================================================

class SecurityAnalyzer(ast.NodeVisitor):

    def __init__(self, filename):
        self.filename = filename
        self.findings = []

    def add(
        self,
        rule_id,
        title,
        severity,
        node,
        description,
        recommendation,
    ):
        self.findings.append(
            Finding(
                rule_id=rule_id,
                title=title,
                severity=severity,
                file=self.filename,
                line=getattr(node, "lineno", 1),
                description=description,
                recommendation=recommendation,
            )
        )

    def visit_Call(self, node):
        name = dotted_name(node.func)

        if name in DANGEROUS_CALLS:
            description, severity = DANGEROUS_CALLS[name]

            self.add(
                "S002" if name in {"eval", "exec"} else "S004",
                description,
                severity,
                node,
                f"Detected call to {name}.",
                "Review the input source and use safer alternatives.",
            )

        if name in {"pickle.loads", "marshal.loads"}:
            self.add(
                "S003",
                "Potentially unsafe deserialization",
                "HIGH",
                node,
                f"Detected call to {name}.",
                "Never deserialize untrusted data using unsafe formats.",
            )

        if name in {"hashlib.md5", "hashlib.sha1"}:
            self.add(
                "S005",
                "Weak cryptographic hash",
                "MEDIUM",
                node,
                f"Detected use of {name}.",
                "Use SHA-256 or a suitable modern cryptographic primitive.",
            )

        if name in {"requests.get", "requests.post"}:
            for keyword in node.keywords:
                if keyword.arg == "verify":
                    if isinstance(keyword.value, ast.Constant):
                        if keyword.value.value is False:
                            self.add(
                                "S006",
                                "TLS certificate verification disabled",
                                "HIGH",
                                node,
                                "TLS verification is explicitly disabled.",
                                "Keep certificate verification enabled.",
                            )

        if name and name.endswith("execute"):
            if node.args and isinstance(node.args[0], ast.JoinedStr):
                self.add(
                    "S007",
                    "Potential SQL injection",
                    "HIGH",
                    node,
                    "SQL query uses an f-string.",
                    "Use parameterized SQL queries.",
                )

        if name == "tempfile.mktemp":
            self.add(
                "S008",
                "Insecure temporary file creation",
                "HIGH",
                node,
                "tempfile.mktemp() can create race conditions.",
                "Use tempfile.NamedTemporaryFile() instead.",
            )

        self.generic_visit(node)

# ============================================================
# SECRET SCANNER
# ============================================================

class SecretScanner:

    def scan(self, source, filename):
        findings = []

        for line_number, line in enumerate(
            source.splitlines(),
            start=1,
        ):
            for title, pattern, severity in SECRET_PATTERNS:
                if pattern.search(line):
                    findings.append(
                        Finding(
                            rule_id="S001",
                            title=title,
                            severity=severity,
                            file=filename,
                            line=line_number,
                            description="Potential secret detected in source code.",
                            recommendation=(
                                "Move credentials into a secure secret manager "
                                "or environment variable and rotate exposed credentials."
                            ),
                        )
                    )

        return findings

# ============================================================
# IMPORT ANALYZER
# ============================================================

class ImportAnalyzer(ast.NodeVisitor):

    def __init__(self):
        self.imports = set()
        self.import_lines = {}

    def visit_Import(self, node):
        for alias in node.names:
            self.imports.add(alias.name.split(".")[0])
            self.import_lines[alias.asname or alias.name.split(".")[0]] = (
                node.lineno
            )

    def visit_ImportFrom(self, node):
        if node.module:
            self.imports.add(node.module.split(".")[0])

            for alias in node.names:
                self.import_lines[alias.asname or alias.name] = node.lineno

    def visit_Name(self, node):
        # Names referenced in executable code.
        pass

class UsageAnalyzer(ast.NodeVisitor):

    def __init__(self):
        self.used_names = set()

    def visit_Name(self, node):
        if isinstance(node.ctx, ast.Load):
            self.used_names.add(node.id)

        self.generic_visit(node)

# ============================================================
# FILE ANALYSIS
# ============================================================

class FileAnalyzer:

    def __init__(self):
        self.secret_scanner = SecretScanner()

    def analyze(self, path, root):
        relative = normalize_path(path.relative_to(root))

        try:
            if path.stat().st_size > MAX_FILE_SIZE:
                return None, [], [], (
                    f"Skipped oversized file: {relative}"
                )

            source = path.read_text(encoding="utf-8")

        except (OSError, UnicodeDecodeError) as error:
            return None, [], [], f"Cannot read {relative}: {error}"

        try:
            tree = ast.parse(source, filename=relative)

        except SyntaxError as error:
            finding = Finding(
                rule_id="PARSE001",
                title="Python syntax error",
                severity="MEDIUM",
                file=relative,
                line=error.lineno or 1,
                description=str(error),
                recommendation="Fix the syntax error before analyzing the file.",
            )

            return None, [finding], [], None

        complexity = ComplexityAnalyzer()
        complexity.visit(tree)

        imports = ImportAnalyzer()
        imports.visit(tree)

        usage = UsageAnalyzer()
        usage.visit(tree)

        security = SecurityAnalyzer(relative)
        security.visit(tree)

        findings = security.findings

        findings.extend(
            self.secret_scanner.scan(source, relative)
        )

        # Approximate unused-import detection.
        for imported_name, line in imports.import_lines.items():
            if imported_name not in usage.used_names:
                findings.append(
                    Finding(
                        rule_id="CODE001",
                        title="Potential unused import",
                        severity="LOW",
                        file=relative,
                        line=line,
                        description=(
                            f"Imported name '{imported_name}' "
                            "was not referenced."
                        ),
                        recommendation="Remove unused imports if unnecessary.",
                    )
                )

        lines = len(source.splitlines())

        # A simple maintainability heuristic, not the
        # formal Microsoft Maintainability Index.
        maintainability = max(
            0,
            min(
                100,
                100
                - complexity.complexity * 1.5
                - complexity.functions * 0.5
                - complexity.classes * 0.3
                - lines * 0.02,
            ),
        )

        metrics = FileMetrics(
            file=relative,
            lines=lines,
            functions=complexity.functions,
            classes=complexity.classes,
            imports=len(imports.imports),
            complexity=complexity.complexity,
            maintainability=round(maintainability, 2),
            sha256=sha256_file(path),
        )

        return metrics, findings, list(imports.imports), None

# ============================================================
# DEPENDENCY GRAPH
# ============================================================

class DependencyGraph:

    def __init__(self):
        self.graph = defaultdict(set)

    def add_module(self, module):
        self.graph.setdefault(module, set())

    def add_dependency(self, source, target):
        self.graph[source].add(target)

    def detect_cycles(self):
        visited = set()
        active = set()
        stack = []
        cycles = []

        def dfs(node):
            visited.add(node)
            active.add(node)
            stack.append(node)

            for neighbor in sorted(self.graph[node]):
                if neighbor not in visited:
                    dfs(neighbor)

                elif neighbor in active:
                    start = stack.index(neighbor)
                    cycle = stack[start:] + [neighbor]

                    if cycle not in cycles:
                        cycles.append(cycle)

            stack.pop()
            active.remove(node)

        for node in sorted(self.graph):
            if node not in visited:
                dfs(node)

        return cycles

    def topological_sort(self):
        indegree = {
            node: 0
            for node in self.graph
        }

        for source, targets in self.graph.items():
            for target in targets:
                if target in indegree:
                    indegree[target] += 1

        queue = sorted(
            node
            for node, degree in indegree.items()
            if degree == 0
        )

        result = []

        while queue:
            node = queue.pop(0)
            result.append(node)

            for neighbor in sorted(self.graph[node]):
                if neighbor not in indegree:
                    continue

                indegree[neighbor] -= 1

                if indegree[neighbor] == 0:
                    queue.append(neighbor)
                    queue.sort()

        if len(result) != len(indegree):
            return None

        return result

# ============================================================
# PROJECT SCANNER
# ============================================================

class ProjectScanner:

    def __init__(self, root):
        self.root = Path(root).resolve()
        self.analyzer = FileAnalyzer()
        self.graph = DependencyGraph()

        self.metrics = []
        self.findings = []
        self.errors = []
        self.module_map = {}

    def discover_files(self):
        if self.root.is_file():
            return [self.root] if self.root.suffix == ".py" else []

        files = []

        for path in self.root.rglob("*.py"):
            relative_parts = path.relative_to(self.root).parts

            if any(
                part in IGNORED_DIRECTORIES
                for part in relative_parts
            ):
                continue

            files.append(path)

        return sorted(files)

    @staticmethod
    def module_name(path, root):
        relative = path.relative_to(root)

        parts = list(relative.with_suffix("").parts)

        if parts[-1] == "__init__":
            parts.pop()

        return ".".join(parts)

    def build_module_map(self, files):
        for path in files:
            module = self.module_name(path, self.root)
            self.module_map[module] = path
            self.graph.add_module(module)

    def resolve_import(self, current_module, imported):
        candidates = [
            imported,
            f"{current_module}.{imported}",
        ]

        for candidate in candidates:
            if candidate in self.module_map:
                return candidate

        return None

    def analyze_file(self, path):
        metrics, findings, imports, error = self.analyzer.analyze(
            path,
            self.root,
        )

        if error:
            self.errors.append(error)

        if metrics:
            self.metrics.append(metrics)

        self.findings.extend(findings)

        current_module = self.module_name(path, self.root)

        for imported in imports:
            target = self.resolve_import(
                current_module,
                imported,
            )

            if target:
                self.graph.add_dependency(
                    current_module,
                    target,
                )

    def scan(self):
        files = self.discover_files()

        if not files:
            raise ValueError("No Python files found.")

        self.build_module_map(files)

        for path in files:
            self.analyze_file(path)

        cycles = self.graph.detect_cycles()

        for cycle in cycles:
            self.findings.append(
                Finding(
                    rule_id="ARCH001",
                    title="Circular module dependency",
                    severity="MEDIUM",
                    file="Project",
                    line=1,
                    description=" -> ".join(cycle),
                    recommendation=(
                        "Refactor module responsibilities to remove "
                        "the circular dependency."
                    ),
                )
            )

        return self.generate_report(len(files), cycles)

    # ========================================================
    # REPORT GENERATION
    # ========================================================

    def generate_report(self, scanned_files, cycles):
        severity_counts = Counter(
            finding.severity
            for finding in self.findings
        )

        risk_points = sum(
            SEVERITY_WEIGHTS.get(finding.severity, 0)
            for finding in self.findings
        )

        risk_score = min(100, risk_points)

        if risk_score >= 70:
            risk_level = "CRITICAL"
        elif risk_score >= 40:
            risk_level = "HIGH"
        elif risk_score >= 20:
            risk_level = "MEDIUM"
        else:
            risk_level = "LOW"

        total_lines = sum(
            metric.lines
            for metric in self.metrics
        )

        total_complexity = sum(
            metric.complexity
            for metric in self.metrics
        )

        average_maintainability = (
            sum(
                metric.maintainability
                for metric in self.metrics
            ) / len(self.metrics)
            if self.metrics
            else 0
        )

        return {
            "metadata": {
                "tool": "Aegis",
                "version": "1.0.0",
                "generated_at": datetime.now(
                    timezone.utc
                ).isoformat(),
                "root": str(self.root),
            },
            "summary": {
                "files_discovered": scanned_files,
                "files_analyzed": len(self.metrics),
                "total_lines": total_lines,
                "total_findings": len(self.findings),
                "risk_score": risk_score,
                "risk_level": risk_level,
                "average_maintainability": round(
                    average_maintainability,
                    2,
                ),
                "total_complexity": total_complexity,
            },
            "severity_counts": dict(severity_counts),
            "findings": [
                asdict(finding)
                for finding in sorted(
                    self.findings,
                    key=lambda item: (
                        -SEVERITY_WEIGHTS.get(item.severity, 0),
                        item.file,
                        item.line,
                    ),
                )
            ],
            "file_metrics": [
                asdict(metric)
                for metric in self.metrics
            ],
            "dependency_cycles": cycles,
            "topological_order": self.graph.topological_sort(),
            "errors": self.errors,
        }

# ============================================================
# HTML REPORT
# ============================================================

def generate_html(report, output_path):
    findings_html = ""

    for finding in report["findings"]:
        severity = finding["severity"]

        findings_html += f"""
        <tr>
            <td>{finding['rule_id']}</td>
            <td>{finding['title']}</td>
            <td class="{severity.lower()}">{severity}</td>
            <td>{finding['file']}:{finding['line']}</td>
            <td>{finding['description']}</td>
            <td>{finding['recommendation']}</td>
        </tr>
        """

    summary = report["summary"]

    html = f"""
    <!DOCTYPE html>
    <html lang="en">
    <head>
        <meta charset="UTF-8">
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <title>Aegis Security Report</title>
        <style>
            body {{
                font-family: Arial, sans-serif;
                background: #101827;
                color: #e5e7eb;
                padding: 30px;
            }}
            h1 {{ color: #60a5fa; }}
            .cards {{
                display: flex;
                flex-wrap: wrap;
                gap: 15px;
            }}
            .card {{
                background: #1e293b;
                padding: 20px;
                border-radius: 10px;
                min-width: 150px;
            }}
            table {{
                width: 100%;
                border-collapse: collapse;
                margin-top: 25px;
                background: #1e293b;
            }}
            th, td {{
                padding: 12px;
                text-align: left;
                border-bottom: 1px solid #334155;
                overflow-wrap: anywhere;
            }}
            th {{ background: #334155; }}
            .critical {{ color: #f87171; }}
            .high {{ color: #fb923c; }}
            .medium {{ color: #facc15; }}
            .low {{ color: #4ade80; }}
            .info {{ color: #93c5fd; }}
        </style>
    </head>
    <body>
        <h1>Aegis Security Audit</h1>
        <p>Generated: {report['metadata']['generated_at']}</p>

        <div class="cards">
            <div class="card">
                <h3>Risk Score</h3>
                <h2>{summary['risk_score']}/100</h2>
            </div>
            <div class="card">
                <h3>Risk Level</h3>
                <h2>{summary['risk_level']}</h2>
            </div>
            <div class="card">
                <h3>Files Analyzed</h3>
                <h2>{summary['files_analyzed']}</h2>
            </div>
            <div class="card">
                <h3>Findings</h3>
                <h2>{summary['total_findings']}</h2>
            </div>
        </div>

        <h2>Security Findings</h2>

        <table>
            <thead>
                <tr>
                    <th>Rule</th>
                    <th>Title</th>
                    <th>Severity</th>
                    <th>Location</th>
                    <th>Description</th>
                    <th>Recommendation</th>
                </tr>
            </thead>
            <tbody>
                {findings_html}
            </tbody>
        </table>
    </body>
    </html>
    """

    Path(output_path).write_text(
        html,
        encoding="utf-8",
    )

# ============================================================
# TERMINAL OUTPUT
# ============================================================

def print_report(report):
    summary = report["summary"]

    print("\n" + "=" * 65)
    print("                    AEGIS SECURITY AUDIT")
    print("=" * 65)

    print(f"Files analyzed:       {summary['files_analyzed']}")
    print(f"Total lines:          {summary['total_lines']}")
    print(f"Total findings:       {summary['total_findings']}")
    print(f"Risk score:           {summary['risk_score']}/100")
    print(f"Risk level:           {summary['risk_level']}")
    print(
        "Maintainability:     "
        f"{summary['average_maintainability']}/100"
    )

    print("\nSEVERITY BREAKDOWN")

    for severity in [
        "CRITICAL",
        "HIGH",
        "MEDIUM",
        "LOW",
        "INFO",
    ]:
        count = report["severity_counts"].get(severity, 0)
        print(f"{severity:12} {count}")

    print("\nTOP FINDINGS")

    for finding in report["findings"][:15]:
        print(
            f"[{finding['severity']}] "
            f"{finding['rule_id']} — "
            f"{finding['file']}:{finding['line']}"
        )

        print(f"  {finding['title']}")
        print(f"  {finding['description']}")

    print("\nDEPENDENCY CYCLES")

    if report["dependency_cycles"]:
        for cycle in report["dependency_cycles"]:
            print(" -> ".join(cycle))
    else:
        print("No circular dependencies detected.")

    print("=" * 65)

# ============================================================
# CLI
# ============================================================

def main():
    parser = argparse.ArgumentParser(
        description="Aegis Intelligent Code Security Analyzer"
    )

    subparsers = parser.add_subparsers(
        dest="command",
        required=True,
    )

    scan_parser = subparsers.add_parser(
        "scan",
        help="Analyze a Python file or project directory.",
    )

    scan_parser.add_argument("path")

    scan_parser.add_argument(
        "--format",
        choices=["terminal", "json", "html"],
        default="terminal",
    )

    scan_parser.add_argument(
        "--output",
        help="Optional output filename.",
    )

    args = parser.parse_args()

    try:
        scanner = ProjectScanner(args.path)
        report = scanner.scan()

        print_report(report)

        if args.format == "json":
            output = args.output or "aegis_report.json"

            Path(output).write_text(
                json.dumps(report, indent=4),
                encoding="utf-8",
            )

            print(f"\nJSON report saved: {output}")

        elif args.format == "html":
            output = args.output or "aegis_report.html"

            generate_html(report, output)

            print(f"\nHTML report saved: {output}")

        if report["summary"]["risk_level"] == "CRITICAL":
            return 2

        return 0

    except (OSError, ValueError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1

    except KeyboardInterrupt:
        print("\nScan interrupted.")
        return 130

if __name__ == "__main__":
    raise SystemExit(main())