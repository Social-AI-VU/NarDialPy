from os import environ

from sic_framework.services.llm import GPT, GPTConf, GPTRequest

from nardial.providers.llm.sic_llm import SICLLMProvider


class OpenAIGPTProvider(SICLLMProvider):
    """The GPT service of SIC (``run-gpt``), with its default model.

    Kept for existing applications. New code uses ``SICLLMProvider``.
    """

    request_class = GPTRequest

    def __init__(self, api_key: str | None = None, timeout: float = 20.0):
        """
        :param api_key: OpenAI key. Default: the environment variable ``OPENAI_API_KEY``.
        :param timeout: Seconds to wait for an answer. After that the request counts as failed.
        """
        key = api_key or environ["OPENAI_API_KEY"]
        self.timeout = timeout
        self._llm = GPT(conf=GPTConf(openai_key=key))
