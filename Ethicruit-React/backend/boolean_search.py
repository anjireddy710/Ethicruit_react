"""Boolean search for candidates and job boards.

Query syntax (operators are case-insensitive):

    python AND (react OR angular) NOT php
    "machine learning" AND aws
    kubernetes docker            <- two terms side by side mean AND

Precedence, tightest first: NOT, AND (also implied between neighbours), OR.
Parentheses group. Double quotes make a phrase.

A term matches a candidate when it appears as a whole word/phrase in the candidate's
name, role, skills or resume text, or when the term resolves to a tracked skill (so "k8s"
matches a candidate whose skills include Kubernetes).
"""
import re
from dataclasses import dataclass

from skills import extract_skills

_TOKEN_RE = re.compile(r'\s*(\(|\)|"[^"]*"|[^\s()"]+)')
_OPERATORS = {"AND", "OR", "NOT"}


class BooleanSyntaxError(ValueError):
    pass


@dataclass(frozen=True)
class Term:
    text: str


@dataclass(frozen=True)
class Node:
    op: str  # "and", "or", "not"
    children: tuple


def tokenize(query):
    tokens, pos, query = [], 0, query.strip()
    while pos < len(query):
        m = _TOKEN_RE.match(query, pos)
        if not m:
            break
        tok = m.group(1)
        pos = m.end()
        if tok in ("(", ")"):
            tokens.append(tok)
        elif tok.startswith('"'):
            phrase = tok[1:-1].strip()
            if not phrase:
                raise BooleanSyntaxError("Empty quoted phrase.")
            tokens.append(Term(phrase))
        elif tok.upper() in _OPERATORS:
            tokens.append(tok.upper())
        else:
            tokens.append(Term(tok))
    # A stray unclosed quote is left over as a bare '"' fragment; reject it explicitly.
    if query.count('"') % 2:
        raise BooleanSyntaxError("Unclosed quote in search.")
    return tokens


class _Parser:
    def __init__(self, tokens):
        self.tokens = tokens
        self.i = 0

    def peek(self):
        return self.tokens[self.i] if self.i < len(self.tokens) else None

    def take(self):
        tok = self.peek()
        self.i += 1
        return tok

    def parse(self):
        if not self.tokens:
            raise BooleanSyntaxError("Enter a search term.")
        node = self.expr()
        if self.peek() is not None:
            raise BooleanSyntaxError(f"Unexpected '{self._show(self.peek())}'.")
        return node

    def expr(self):
        parts = [self.conj()]
        while self.peek() == "OR":
            self.take()
            parts.append(self.conj())
        return parts[0] if len(parts) == 1 else Node("or", tuple(parts))

    def conj(self):
        parts = [self.unary()]
        while True:
            nxt = self.peek()
            if nxt == "AND":
                self.take()
                parts.append(self.unary())
            elif nxt is not None and nxt != ")" and nxt != "OR":
                # implicit AND between neighbouring factors
                parts.append(self.unary())
            else:
                break
        return parts[0] if len(parts) == 1 else Node("and", tuple(parts))

    def unary(self):
        if self.peek() == "NOT":
            self.take()
            return Node("not", (self.unary(),))
        return self.atom()

    def atom(self):
        tok = self.peek()
        if tok is None:
            raise BooleanSyntaxError("The query ends unexpectedly.")
        if tok == "(":
            self.take()
            node = self.expr()
            if self.peek() != ")":
                raise BooleanSyntaxError("Missing closing ')'.")
            self.take()
            return node
        if isinstance(tok, Term):
            self.take()
            return tok
        raise BooleanSyntaxError(f"Unexpected '{self._show(tok)}'.")

    @staticmethod
    def _show(tok):
        return tok.text if isinstance(tok, Term) else tok


def parse(query):
    """Parse a boolean query into an expression tree. Raises BooleanSyntaxError."""
    return _Parser(tokenize(query or "")).parse()


def _norm(text):
    return re.sub(r"\s+", " ", text.strip().lower())


def candidate_corpus(candidate):
    """Lower-cased searchable text for one candidate record (dict)."""
    skills = candidate.get("skills") or []
    if isinstance(skills, str):
        skills = [s.strip() for s in skills.split(",") if s.strip()]
    parts = [candidate.get("name") or "", candidate.get("role") or "",
             " ".join(skills), candidate.get("parsed_resume") or ""]
    return _norm(" ".join(parts)), {s.lower() for s in skills}


def _term_matches(term, corpus, skill_names):
    needle = _norm(term.text)
    if re.search(rf"(?<!\w){re.escape(needle)}(?!\w)", corpus):
        return True
    canonical = extract_skills(term.text, fuzzy=False)
    return any(s.lower() in skill_names for s in canonical)


def _eval(node, corpus, skill_names):
    if isinstance(node, Term):
        return _term_matches(node, corpus, skill_names)
    if node.op == "not":
        return not _eval(node.children[0], corpus, skill_names)
    results = (_eval(c, corpus, skill_names) for c in node.children)
    return all(results) if node.op == "and" else any(results)


def matches(query_or_tree, candidate):
    """True when the candidate satisfies the boolean query."""
    tree = parse(query_or_tree) if isinstance(query_or_tree, str) else query_or_tree
    corpus, skill_names = candidate_corpus(candidate)
    return _eval(tree, corpus, skill_names)


def search_candidates(query, candidates):
    tree = parse(query)
    return [c for c in candidates if matches(tree, c)]
