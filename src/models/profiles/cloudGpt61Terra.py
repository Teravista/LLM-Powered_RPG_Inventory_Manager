MODEL_NAME = "gpt-6.1-terra"
API_BASE_URL = "https://api.openai.com/v1"

# Match the Luna benchmark's reasoning setting on the Responses tool endpoint.
REASONING_EFFORT = "none"

# Standard token rates from https://developers.openai.com/api/docs/models/gpt-6.1-terra
COMPARISON_PRICING_USD_PER_MILLION_TOKENS = {
    "input": 1.00,
    "output": 5.00,
    "cache_hit": 0.05,
}
