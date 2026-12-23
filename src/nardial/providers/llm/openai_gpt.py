from os import environ

from sic_framework.services.llm.openai_gpt import GPT
from sic_framework.services.llm import GPTConf, GPTRequest

from nardial.providers.llm import Message


class OpenAIGPTProvider:
    def __init__(self, api_key: str | None = None, timeout: float = 20.0):
        """
        :param api_key: OpenAI key. Default: the environment variable ``OPENAI_API_KEY``.
        :param timeout: Seconds to wait for an answer. After that the request counts as failed.
        """
        key = api_key or environ["OPENAI_API_KEY"]
        self.timeout = timeout
        self._gpt = GPT(conf=GPTConf(openai_key=key))

    def complete(self, messages: list[Message], system_prompt: str = "") -> str:
        if not messages:
            return ""
        *history, last = messages
        prompt = last.content if last.role == "user" else None
        context = [{"role": m.role, "content": m.content} for m in history] or None
        resp = self._gpt.request(GPTRequest(
            prompt=prompt,
            context_messages=context,
            system_message=system_prompt or None,
        ), timeout=self.timeout)
        # Older SIC versions have no error field
        error = getattr(resp, "error", None)
        if error:
            # An empty text would count as an answer: the robot says nothing and starts to listen
            raise RuntimeError("The LLM gave no answer. {}".format(error))
        return (resp.response or "").strip()
