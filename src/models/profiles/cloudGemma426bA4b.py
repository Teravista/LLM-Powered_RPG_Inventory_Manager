from ..SlidingWindowRateLimiterClass import SlidingWindowRateLimiter


API_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
MODEL_NAME = "gemma-4-26b-a4b-it"
RATE_LIMITING_ENABLED = True
COMPARISON_PRICING_USD_PER_MILLION_TOKENS = {
    "input": 0.15,
    "output": 0.60,
    "cache_hit": 0.015,
}
RATE_LIMITER = SlidingWindowRateLimiter(
    requests_per_minute=30,
    input_tokens_per_minute=16_000,
    safety_factor=0.9,
)
