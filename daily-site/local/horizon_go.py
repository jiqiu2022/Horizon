"""Start Horizon with the headers OpenCode Go requires and with fulltext.py, trust.py, pictures.py, and wechat.py.

Go rejects requests without x-opencode-session and asks clients to send their own user agent:
https://opencode.ai/docs/console/go/ and https://opencode.ai/docs/console/gateways/
Horizon has no setting for custom headers, so they are added here, for opencode.ai only.
"""
import hashlib
import re
import uuid

from src import __version__
from src.ai import client as ai_client
from src.ai import enricher as ai_enricher

RUN_ID = uuid.uuid4().hex
USER_AGENT = f"horizon/{__version__} (+https://github.com/Thysrael/Horizon)"


def session_id(messages) -> str:
    """One ID per conversation: retries and translations of an item start the same way."""
    start = "\n".join(str(m["content"])[:600] if m["role"] == "user" else str(m["content"]) for m in messages)
    return "ses_" + hashlib.sha256(f"{RUN_ID}\n{start}".encode()).hexdigest()[:26]


def install() -> None:
    original_init = ai_client.OpenAIClient.__init__

    def __init__(self, config):
        original_init(self, config)
        if self.client.base_url.host != "opencode.ai":
            return
        completions = self.client.chat.completions
        create = completions.create

        async def create_with_headers(**kwargs):
            headers = {"x-opencode-session": session_id(kwargs["messages"]), "User-Agent": USER_AGENT}
            return await create(**kwargs, extra_headers=headers)

        completions.create = create_with_headers
        assert self.client.chat.completions.create is create_with_headers

    ai_client.OpenAIClient.__init__ = __init__


_CODE = r"`?tool-\d+(?:-\d+)?`?"
_CODE_GROUP = re.compile(rf"\s*[(\[（【]\s*(?:see\s+)?{_CODE}(?:(?:\s*[,，;；、]\s*|\s+)(?:and\s+)?{_CODE})*\s*[)\]）】]")
_BARE_CODE = re.compile(_CODE)


def strip_codes(text: str) -> str:
    """Remove search result IDs such as (tool-1-1): the references are listed under each story."""
    return _BARE_CODE.sub("a linked source", _CODE_GROUP.sub("", text))


def install_cleanup() -> None:
    original = ai_enricher.ContentEnricher._localized_artifact

    def _localized_artifact(generated, profile, language, sources):
        artifact = original(generated, profile, language, sources)
        artifact.title = strip_codes(artifact.title)
        for block in artifact.blocks:
            block.title, block.content = strip_codes(block.title), strip_codes(block.content)
        return artifact

    ai_enricher.ContentEnricher._localized_artifact = staticmethod(_localized_artifact)


if __name__ == "__main__":
    import fulltext  # next to this file, like the others
    import pictures
    import trust
    import wechat
    install()
    install_cleanup()
    fulltext.install()
    trust.install()
    pictures.install()
    wechat.install()
    from src.main import main
    main()
