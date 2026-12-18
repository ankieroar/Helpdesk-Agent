"""Skill activation and SKILL.md loader. Owned by C (C3.1)."""


def should_load(intent: str, text: str) -> bool:
    raise NotImplementedError("C3.1: implement should_load in helpdesk/skills.py")


def load_skill(name: str = "returns") -> str:
    raise NotImplementedError("C3.1: implement load_skill in helpdesk/skills.py")
