from ..modelRequestLimits import MAX_OUTPUT_TOKENS


MODEL_NAME = "gpt-6-luna"
API_BASE_URL = "https://api.openai.com/v1"

# Luna's Chat Completions endpoint supports inventory tools with reasoning disabled.
CHAT_COMPLETION_OPTIONS = {
    "reasoning_effort": "none",
    "max_completion_tokens": MAX_OUTPUT_TOKENS,
    "temperature": 0.0,
}

# Standard token rates from https://developers.openai.com/api/docs/models/gpt-6-luna
COMPARISON_PRICING_USD_PER_MILLION_TOKENS = {
    "input": 0.10,
    "output": 0.50,
    "cache_hit": 0.01,
}
