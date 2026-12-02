"""Regression table for is_context_too_long_error provider coverage + guard.

Covers the two-tier classifier in agentao/context_manager.py: positive provider
patterns must be detected as overflow; throttling/rate-limit errors must NOT be,
even when they contain a fallback overflow phrase ("too many tokens").
"""

import pytest

from agentao.context_manager import is_context_too_long_error


# (label, error_message) — each must be classified as a context overflow.
OVERFLOW_CASES = [
    ("anthropic_tokens", "prompt is too long: 213462 tokens > 200000 maximum"),
    ("anthropic_413", '413 {"error":{"type":"request_too_large","message":"Request exceeds the maximum size"}}'),
    ("openai_window", "Your input exceeds the context window of this model"),
    ("openai_maxlen_tokens", "Requested token count exceeds the model's maximum context length of 131072 tokens"),
    ("openai_maxlen_paren", "Input length (265330) exceeds model's maximum context length (262144)."),
    ("generic_code", "Error code: context_length_exceeded"),
    ("bedrock", "input is too long for requested model"),
    ("google", "The input token count (1196265) exceeds the maximum number of tokens allowed (1048575)"),
    ("xai", "This model's maximum prompt length is 131072 but the request contains 537812 tokens"),
    ("groq", "Please reduce the length of the messages or completion"),
    ("openrouter", "This endpoint's maximum context length is 32768 tokens. However, you requested more"),
    ("poolside", "Input length 5000 exceeds the maximum allowed input length of 4096 tokens."),
    ("together", "The input (9000 tokens) is longer than the model's context length (8192 tokens)."),
    ("mistral", "Prompt contains 40000 tokens, too large for model with 32768 maximum context length"),
    ("llama_cpp", "the request exceeds the available context size, try increasing it"),
    ("lm_studio", "tokens to keep from the initial prompt is greater than the context length"),
    ("kimi", "Your request exceeded model token limit: 131072 (requested: 200000)"),
    ("ollama", "prompt too long; exceeded max context length by 1200 tokens"),
    ("zai_glm", "tokens in request more than max tokens allowed"),
    ("configured_context_size", "Prompt has 5,958,968 tokens, but the configured context size is 256,000 tokens"),
    # Measured on dashscope.aliyuncs.com, qwen3.8-flash, 2026-10-09 (#484).
    ("dashscope_range", "<400> InternalError.Algo.InvalidParameter: Range of input length should be [1, 983616]"),
    # Broad forms the old substring matcher caught — must not regress to stricter regex.
    ("reduce_length_prompt", "Please reduce the length of the prompt and try again"),
    ("maxlen_no_digits", "Your request exceeds the maximum context length for this model"),
    # Strings Strands classifies (models/_openai_errors.py, models/anthropic.py) that
    # this table missed — a missed overflow ends the turn as llm_error, uncompacted.
    ("bedrock_mantle", "prompt tokens (1200008) exceed model maximum (1050000) for openai.gpt-5.6-terra"),
    ("openai_customer_max", "exceed customer model maximum"),
    ("vllm_max_model_len", "the engine prompt length exceeds the max_model_len"),
    ("text_bytes", "too many total text bytes"),
    ("anthropic_window", "Input length exceeds context window"),
    ("anthropic_in_out", "input and output tokens exceed your context limit"),
    # LiteLLM's pre-call check, HTTP 400 (pi-mono d3398f826, #11494).
    ("litellm_pre_call", '400: {"message":"litellm.ContextWindowExceededError: litellm.BadRequestError: litellm._pre_call_checks: Context Window exceeded for given call. No models have context window large enough for this call.\nModel=Qwen3.8-Flash-Next, Max Input Tokens=262144, Got=265262\nmodel=Qwen3.8-Flash-Next. context_window_fallbacks=None. fallbacks=[]."}'),
    # The error code standing alone, or JSON-quoted, still counts.
    ("request_too_large_bare", "request_too_large"),
    ("request_too_large_400_json", '400 {"error":{"type":"request_too_large","message":"Request exceeds the maximum size"}}'),
    ("request_too_large_upper", "REQUEST_TOO_LARGE"),
]

# (label, error_message) — transient/non-overflow errors that must classify False.
NON_OVERFLOW_CASES = [
    ("bedrock_throttle", "ThrottlingException: Too many tokens, please wait before trying again."),
    ("rate_limit", "429 rate limit exceeded, please retry"),
    ("too_many_requests", "Too Many Requests"),
    ("service_unavailable", "Service unavailable: please retry later"),
    ("unrelated", "Invalid API key provided"),
    # Strands' negative cases: "model maximum" without "exceed" is not an overflow.
    ("max_output_positive", "model maximum output tokens must be a positive integer"),
    ("model_unavailable", "requested model openai.gpt-5.6-terra is not available in this region"),
    # DashScope's error code covers every invalid parameter, so it is not an
    # overflow on its own. Measured on dashscope.aliyuncs.com, qwen3.8-flash,
    # 2026-10-09 (#484); the last two are refused images (#480).
    ("dashscope_temperature", "<400> InternalError.Algo.InvalidParameter: Temperature should be in [0.0, 2.0)"),
    ("dashscope_max_tokens", "<400> InternalError.Algo.InvalidParameter: Range of max_tokens should be [1, 131072]"),
    ("dashscope_roles", '<400> InternalError.Algo.InvalidParameter: Role must be in ["user", "assistant", "system", "function", "plugin", "tool"] and the role in last message must be in ["user", "function", "tool"]'),
    ("dashscope_image_format", "<400> InternalError.Algo.InvalidParameter: The image format is illegal and cannot be opened"),
    ("dashscope_image_size", "<400> InternalError.Algo.InvalidParameter: The image length and width do not meet the model restrictions. [height:8 or width:8 must be larger than 10]"),
    # An output-limit setting, which compaction cannot fix.
    ("max_tokens_over_model_max", "max_tokens (100000) exceeds model maximum (64000)"),
    ("bedrock_max_tokens_after_input", "Malformed input request: max_tokens (200000) exceeds model maximum (64000)"),
    # ``request_too_large`` inside a longer identifier is not Anthropic's error
    # code (pi-mono 32c7f6d7b). A false overflow compacts history for nothing.
    ("request_too_large_prefixed", '400 {"code":"plugin_request_too_large","message":"plugin input rejected"}'),
    ("request_too_large_in_flag", "400 invalid_request_error: my_plugin_request_too_large_flag was set"),
    ("request_too_large_letter_before", "Unknown error code xrequest_too_large"),
    ("request_too_large_digit_after", "Unknown error code request_too_large2"),
    ("request_too_large_suffixed", "Unknown error code request_too_large_flag"),
    # LiteLLM's phrase counts only as its pre-call check says it: a bare
    # "context window exceeded" can be an output-limit error.
    ("context_window_exceeded_by_max_tokens", "max_tokens (300000): context window exceeded"),
]


@pytest.mark.parametrize("label,msg", OVERFLOW_CASES, ids=[c[0] for c in OVERFLOW_CASES])
def test_detected_as_overflow(label, msg):
    assert is_context_too_long_error(Exception(msg)) is True


@pytest.mark.parametrize("label,msg", NON_OVERFLOW_CASES, ids=[c[0] for c in NON_OVERFLOW_CASES])
def test_not_overflow(label, msg):
    assert is_context_too_long_error(Exception(msg)) is False
