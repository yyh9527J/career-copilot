"""大模型工厂：OpenAI 兼容接口，便于测试时注入 FakeLLM。"""

from __future__ import annotations

from langchain_openai import ChatOpenAI

from career_copilot.config import Settings


def build_llm(settings: Settings) -> ChatOpenAI:
    """按当前提供商构造 OpenAI 兼容客户端；缺密钥时明确报错。"""
    connection = settings.llm_connection()
    if not connection["api_key"]:
        env_key = f"{connection['provider'].upper()}_API_KEY"
        raise ValueError(
            f"未配置 {connection['label']} 的 API Key（{env_key}），"
            "请在页面右上角「API 设置」中填写，或切换其他模型服务。"
        )
    return ChatOpenAI(
        model=connection["model"],
        api_key=connection["api_key"],
        base_url=connection["base_url"],
        temperature=connection["temperature"],
    )
