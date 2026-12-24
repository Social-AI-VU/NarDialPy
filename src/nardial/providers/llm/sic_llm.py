from sic_framework.services.llm import LLM, LLMConf, LLMRequest

from nardial.providers.llm import Message


class SICLLMProvider:
    """LLM provider backed by the SIC LLM service, for OpenAI, Anthropic, a model in the lab and more.

    Requires ``pip install "nardial[llm]"`` and the service running (``run-llm``).
    """

    request_class = LLMRequest

    def __init__(self, conf: LLMConf, timeout: float = 20.0, ip: str = "localhost"):
        """
        :param conf: Which provider and model to use, and their settings.
        :param timeout: Seconds to wait for an answer. After that the request counts as failed.
        :param ip: The machine that runs the service.
        """
        self.timeout = timeout
        self._llm = LLM(ip=ip, conf=conf)

    def complete(self, messages: list[Message], system_prompt: str = "") -> str:
        if not messages:
            return ""
        *history, last = messages
        prompt = last.content if last.role == "user" else None
        context = [{"role": m.role, "content": m.content} for m in history] or None
        resp = self._llm.request(self.request_class(
            prompt=prompt,
            context_messages=context,
            system_message=system_prompt or None,
        ), timeout=self.timeout)
        if resp.error:
            # An empty text would count as an answer: the robot says nothing and starts to listen
            raise RuntimeError("The LLM gave no answer. {}".format(resp.error))
        return (resp.response or "").strip()
