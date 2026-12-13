"""One structured-output helper over the configured hosted or local model."""

import json
import os


def available() -> bool:
    return bool(os.environ.get("GROQ_API_KEY") or os.environ.get("OLLAMA_MODEL"))


def structured(schema, instruction: str, payload: dict, max_tokens: int = 4096):
    from langchain_core.messages import HumanMessage, SystemMessage

    if os.environ.get("GROQ_API_KEY"):
        from langchain_groq import ChatGroq

        llm = ChatGroq(
            model=os.environ.get("GROQ_MODEL", "openai/gpt-oss-20b"),
            temperature=0,
            timeout=60,
            max_retries=2,
            max_tokens=max_tokens,
        )
    elif os.environ.get("OLLAMA_MODEL"):
        from langchain_ollama import ChatOllama

        llm = ChatOllama(model=os.environ["OLLAMA_MODEL"], temperature=0)
    else:
        raise ValueError("Set GROQ_API_KEY (free plan) or OLLAMA_MODEL to use this feature.")
    model = llm.with_structured_output(schema, method="json_schema")
    return model.invoke(
        [SystemMessage(content=instruction), HumanMessage(content=json.dumps(payload))]
    )
