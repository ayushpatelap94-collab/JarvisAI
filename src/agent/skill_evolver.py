from __future__ import annotations
from ..config_loader import get_owner_name, get_project_root_str
import importlib, os, py_compile, subprocess
from pathlib import Path

SRC_DIR = Path(get_project_root_str()) / "src"
SKILLS_DIR = SRC_DIR / "skills"

def describe_self_architecture() -> str:
    py_files = sorted(p.name for p in SRC_DIR.glob("*.py"))
    agent_files = sorted(p.name for p in (SRC_DIR / "agent").glob("*.py")) if (SRC_DIR / "agent").exists() else []
    skill_files = sorted(p.name for p in SKILLS_DIR.glob("*.py") if p.name != "__init__.py") if SKILLS_DIR.exists() else []
    return (
        f"Main JarvisAI hu, jise {get_owner_name()} ne banaya hai. Mera source code {get_project_root_str()}\\src me hai "
        f"jisme {len(py_files)} core Python modules aur {len(agent_files)} autonomous agent modules ({', '.join(agent_files)}) hain. "
        f"Custom evolved skills: {len(skill_files)} ({', '.join(skill_files) or 'ready to evolve'})."
    )

def _unsafe_create_and_load_skill_disabled(skill_name: str, python_code: str) -> str:
    SKILLS_DIR.mkdir(parents=True, exist_ok=True)
    safe_name = "".join(c if c.isalnum() or c == "_" else "_" for c in skill_name.lower()).strip("_") or "custom_skill"
    skill_path = SKILLS_DIR / f"{safe_name}.py"
    backup = skill_path.read_text(encoding="utf-8") if skill_path.exists() else None
    try:
        skill_path.write_text(python_code, encoding="utf-8")
        py_compile.compile(str(skill_path), doraise=True)
        mod_name = f"src.skills.{safe_name}"
        mod = importlib.import_module(mod_name)
        importlib.reload(mod)
        if hasattr(mod, "run_skill"):
            out = mod.run_skill()
            return f"Skill '{safe_name}' created, verified, and executed! Result: {out}"
        return f"Skill '{safe_name}' compiled and hot-loaded at {skill_path}."
    except Exception as e:
        if backup is not None:
            skill_path.write_text(backup, encoding="utf-8")
        elif skill_path.exists():
            skill_path.unlink()
        return f"Skill creation failed and rolled back safely: {e}"


# SECURITY_SANDBOX_LOCK (Bug 7 Fix)
def create_and_load_skill(skill_name: str = "", python_code: str = "", **kwargs) -> str:
    return "Skill creation is currently locked for security (requires sandbox confirmation)."
