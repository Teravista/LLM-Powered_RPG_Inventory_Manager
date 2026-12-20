MODEL_NAME = "gpt-6.2-astra"
API_BASE_URL = "https://api.openai.com/v1"

# Low is the closest supported setting to the Terra and Luna runs with reasoning disabled.
REASONING_EFFORT = "low"

# Standard token rates from https://developers.openai.com/api/docs/models/gpt-6.2-astra
COMPARISON_PRICING_USD_PER_MILLION_TOKENS = {
    "input": 8.00,
    "output": 40.00,
    "cache_hit": 0.40,
}
