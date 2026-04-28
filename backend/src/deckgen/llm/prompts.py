from pathlib import Path
from jinja2 import Environment, FileSystemLoader, StrictUndefined

from deckgen.config import settings

_PROMPTS_DIR = Path(__file__).parent.parent.parent.parent / "prompts"


def _make_env() -> Environment:
    return Environment(
        loader=FileSystemLoader(str(_PROMPTS_DIR)),
        undefined=StrictUndefined,
        auto_reload=settings.is_development,
        trim_blocks=True,
        lstrip_blocks=True,
    )


# Singleton environment — recreated on each render call in dev (auto_reload
# handles hot-reload internally); in production, one instance is reused.
_env: Environment = _make_env()


def render(name: str, **context: object) -> str:
    """Render a prompt template by name.

    Args:
        name: Template filename without the .j2 extension
              (e.g. "deck_generation", "turn_narrative").
        **context: Variables passed to the template.

    Returns:
        The rendered prompt string, ready to send to the LLM.

    Raises:
        jinja2.TemplateNotFound: If the template file does not exist.
        jinja2.UndefinedError: If a required template variable is missing.
    """
    template = _env.get_template(f"{name}.j2")
    return template.render(**context)
