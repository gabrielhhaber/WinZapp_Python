"""The language model servers a person can run, for AI media and translation.

One table, because every one of them speaks the OpenAI chat protocol
(``/models`` and ``/chat/completions`` under a base address) and differs only in
its name and the address it usually answers on. A server that is not here (vLLM,
llamafile, ...) works too: "OpenAI Compatible" takes any address. Sources of the
addresses: docs/reference/ai-media.md, "Local models".

Two addresses may be equal (llama.cpp, LocalAI and MLX all use 8080): the
address is where to look, never a proof of which program answered.
"""
import sys
from dataclasses import dataclass

#: What a chat model server takes: pictures (with a vision model) and text.
IMAGE_AND_TEXT = frozenset({"image", "text"})


@dataclass(frozen=True)
class LocalServer:
    #: Message translation's id; AI media puts ``local_`` before it, because the
    #: two features keep separate settings.
    id: str
    name: str
    #: The usual address, "" for a server that has none (Foundry Local picks a
    #: port each time it starts, unless the person fixes one).
    url: str
    capabilities: frozenset = IMAGE_AND_TEXT
    #: Runs on Apple computers only: not listed elsewhere.
    mac_only: bool = False


SERVERS = (
    LocalServer("ollama", "Ollama", "http://localhost:11434/v1"),
    LocalServer("lm_studio", "LM Studio", "http://localhost:1234/v1"),
    LocalServer("llama_cpp", "llama.cpp", "http://localhost:8080/v1"),
    LocalServer("jan", "Jan", "http://localhost:1337/v1"),
    LocalServer("koboldcpp", "KoboldCpp", "http://localhost:5001/v1"),
    # Its local server answers text only.
    LocalServer("gpt4all", "GPT4All", "http://localhost:4891/v1", frozenset({"text"})),
    LocalServer("text_generation_webui", "Text Generation WebUI", "http://localhost:5000/v1"),
    LocalServer("localai", "LocalAI", "http://localhost:8080/v1"),
    LocalServer("lemonade", "Lemonade", "http://localhost:13305/api/v1"),
    LocalServer("docker_model_runner", "Docker Model Runner", "http://localhost:12434/engines/v1"),
    LocalServer("foundry_local", "Foundry Local", ""),
    LocalServer("mlx", "MLX", "http://localhost:8080/v1", mac_only=True),
    LocalServer("omlx", "oMLX", "http://localhost:8000/v1", mac_only=True),
)

#: AI media's entry for any other server. Translation has its own, older one
#: ("custom_openai"), under the same name.
OTHER = LocalServer("openai_compatible", "OpenAI Compatible", "")


def available(platform=None):
    """The servers of ``SERVERS`` that exist on this kind of computer."""
    mac = (platform or sys.platform) == "darwin"
    return tuple(server for server in SERVERS if mac or not server.mac_only)
