import asyncio
import json
import os
import re
from typing import Any

import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "gemma3:1b")

BASE_DIR = os.path.dirname(__file__)
server_params = StdioServerParameters(
    command="python",
    args=[os.path.join(BASE_DIR, "bmi_server.py")]
)

def _extract_ollama_text(response_data: Any) -> str:
    """
    Extract assistant text from various Ollama/OpenAI-compatible response shapes.
    """
    if isinstance(response_data, dict):
        if "choices" in response_data and isinstance(response_data["choices"], list) and response_data["choices"]:
            choice = response_data["choices"][0]
            if isinstance(choice, dict):
                message = choice.get("message")
                if isinstance(message, dict):
                    content = message.get("content")
                    if isinstance(content, str):
                        return content.strip()

                text = choice.get("text")
                if isinstance(text, str):
                    return text.strip()

        if "response" in response_data and isinstance(response_data["response"], str):
            return response_data["response"].strip()

        if "output" in response_data:
            output = response_data["output"]
            if isinstance(output, str):
                return output.strip()
            if isinstance(output, list) and output:
                return str(output[0]).strip()

    if isinstance(response_data, str):
        return response_data.strip()

    return json.dumps(response_data, ensure_ascii=False)


def _extract_json_object(text: str) -> dict:
    """
    Extract a JSON object from:
    - plain JSON
    - fenced ```json ... ```
    - mixed text containing one JSON object
    """
    if not text or not text.strip():
        raise ValueError("LLM returned an empty response")

    text = text.strip()

    # 1) Direct parse
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
        raise ValueError("JSON was valid but not an object")
    except json.JSONDecodeError:
        pass

    # 2) Fenced JSON block
    fenced_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if fenced_match:
        parsed = json.loads(fenced_match.group(1))
        if isinstance(parsed, dict):
            return parsed
        raise ValueError("Fenced JSON was valid but not an object")

    # 3) First object-like block in text
    object_match = re.search(r"(\{.*\})", text, re.DOTALL)
    if object_match:
        parsed = json.loads(object_match.group(1))
        if isinstance(parsed, dict):
            return parsed
        raise ValueError("Embedded JSON was valid but not an object")

    raise ValueError(f"Could not extract JSON object from LLM response:\n{text}")


def parse_mcp_tool_result(result: Any) -> Any:
    """
    Safely parse MCP tool results.

    Tries:
    1. structuredContent
    2. content blocks with .text
    3. JSON-decoding text blocks when possible
    4. fallback string conversion
    """
    if result is None:
        return None

    structured = getattr(result, "structuredContent", None)
    if structured is not None:
        return structured

    content = getattr(result, "content", None)
    if content:
        values = []

        for block in content:
            block_text = getattr(block, "text", None)
            if isinstance(block_text, str):
                stripped = block_text.strip()
                try:
                    values.append(json.loads(stripped))
                except Exception:
                    values.append(stripped)
                continue

            if isinstance(block, dict) and "text" in block:
                raw_text = str(block["text"]).strip()
                try:
                    values.append(json.loads(raw_text))
                except Exception:
                    values.append(raw_text)
                continue

            block_data = getattr(block, "data", None)
            if block_data is not None:
                values.append(block_data)
                continue

            values.append(str(block))

        return values[0] if len(values) == 1 else values

    for attr in ("result", "data", "output"):
        value = getattr(result, attr, None)
        if value is not None:
            return value

    return str(result)


async def llm_client(message: str) -> str:
    """
    Send a prompt to Ollama and return assistant text.
    """
    url = OLLAMA_URL.rstrip("/") + "/v1/chat/completions"

    payload = {
        "model": OLLAMA_MODEL,
        "messages": [
            {
                "role": "system",
                "content": (
                    "You are an intelligent assistant. "
                    "Follow the requested output format exactly."
                ),
            },
            {"role": "user", "content": message},
        ],
        "temperature": 0.2,
        "max_tokens": 250,
    }

    async with httpx.AsyncClient(timeout=120) as client:
        response = await client.post(url, json=payload)
        response.raise_for_status()
        data = response.json()

    # print("Raw Ollama response:")
    # print(json.dumps(data, indent=2, ensure_ascii=False))

    return _extract_ollama_text(data)


def get_prompt_to_identify_tool_and_arguments(query: str, tools: list[Any]) -> str:
    """
    Build a prompt that asks the LLM either to:
    - return a tool call JSON object
    - or answer directly if no tool is needed
    """
    tools_description = "\n".join(
        f"- name: {tool.name}\n"
        f"  description: {tool.description}\n"
        f"  inputSchema: {json.dumps(tool.inputSchema, ensure_ascii=False)}"
        for tool in tools
    )

    return (
        "You are a helpful assistant with access to these tools.\n\n"
        f"{tools_description}\n\n"
        "Decide whether the user's query requires a tool.\n"
        f"User query: {query}\n\n"
        "Rules:\n"
        "1. If a tool is needed, respond ONLY with a valid JSON object.\n"
        "2. Do not use markdown fences.\n"
        "3. Do not add explanations before or after the JSON.\n"
        "4. Use proper JSON numbers for numeric arguments, not strings.\n"
        "5. If no tool is needed, reply normally in plain text.\n\n"
        "Tool-call JSON format:\n"
        "{\n"
        '  "tool": "tool-name",\n'
        '  "arguments": {\n'
        '    "arg1": 123,\n'
        '    "arg2": "value"\n'
        "  }\n"
        "}\n"
    )


def validate_tool_call(tool_call: dict, available_tools: dict[str, Any]) -> tuple[str, dict]:
    """
    Validate the JSON tool call shape and ensure the tool exists.
    """
    if not isinstance(tool_call, dict):
        raise ValueError(f"Tool call must be a dict, got {type(tool_call).__name__}")

    if "tool" not in tool_call:
        raise ValueError("Tool call JSON is missing 'tool'")

    if "arguments" not in tool_call:
        raise ValueError("Tool call JSON is missing 'arguments'")

    tool_name = tool_call["tool"]
    arguments = tool_call["arguments"]

    if not isinstance(tool_name, str) or not tool_name.strip():
        raise ValueError("'tool' must be a non-empty string")

    if not isinstance(arguments, dict):
        raise ValueError("'arguments' must be a JSON object / dict")

    if tool_name not in available_tools:
        raise ValueError(
            f"Unknown tool requested by LLM: {tool_name}. "
            f"Available tools: {list(available_tools.keys())}"
        )

    return tool_name, arguments


def format_final_output(tool_name: str, arguments: dict, parsed_result: Any) -> str:
    """
    Format tool result for display.
    Special-cases BMI; falls back to generic formatting for all others.
    """
    if tool_name == "calculate_bmi":
        weight = arguments.get("weight_kg")
        height = arguments.get("height_m")

        # If parsed_result is {"result": 22.86}, use that
        if isinstance(parsed_result, dict) and "result" in parsed_result:
            bmi_value = parsed_result["result"]
        else:
            bmi_value = parsed_result

        try:
            bmi_value = float(bmi_value)
            return f"BMI for weight {weight}kg and height {height}m is {bmi_value:.2f}"
        except Exception:
            return f"BMI for weight {weight}kg and height {height}m is {bmi_value}"

    return (
        f"Tool '{tool_name}' executed successfully.\n"
        f"Arguments: {arguments}\n"
        f"Result: {parsed_result}"
    )


async def run(query: str):
    async with stdio_client(server_params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()

            tools_result = await session.list_tools()
            tools = tools_result.tools
            available_tools = {tool.name: tool for tool in tools}

            print("Available tools:", list(available_tools.keys()))

            prompt = get_prompt_to_identify_tool_and_arguments(query, tools)

            try:
                llm_response = await llm_client(prompt)
                print(f"LLM Response: {llm_response!r}")
            except Exception as e:
                raise RuntimeError(f"LLM request failed: {e}") from e

            # If tool-call JSON exists, use it. Otherwise treat response as direct answer.
            try:
                tool_call = _extract_json_object(llm_response)
            except Exception:
                print("Direct response:")
                print(llm_response)
                return

            try:
                tool_name, arguments = validate_tool_call(tool_call, available_tools)
            except Exception as e:
                raise RuntimeError(f"Invalid tool call from LLM: {e}") from e

            try:
                result = await session.call_tool(tool_name, arguments=arguments)
            except Exception as e:
                raise RuntimeError(f"Tool '{tool_name}' execution failed: {e}") from e

            parsed_result = parse_mcp_tool_result(result)
            final_output = format_final_output(tool_name, arguments, parsed_result)
            print(final_output)


if __name__ == "__main__":
    # query = "roll a dice and if value is greater then 3 then say you won otherwise say you lost"
    query = "Calculate BMI for a person with weight 79kg and height 1.55m"
    asyncio.run(run(query))