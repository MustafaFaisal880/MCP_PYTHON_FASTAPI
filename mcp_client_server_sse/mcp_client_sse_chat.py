# import asyncio
# import json
# import re
# from typing import Optional

# import httpx
# from dotenv import load_dotenv
# from loguru import logger
# from mcp import ClientSession
# from mcp.client.sse import sse_client
# from openai import OpenAI

# load_dotenv()  # load environment variables from .env

# # Patch AsyncClient to follow redirects automatically
# _orig_request = httpx.AsyncClient.request


# async def _patched_request(self, method, url, *args, **kwargs):
#     kwargs.setdefault("follow_redirects", True)
#     return await _orig_request(self, method, url, *args, **kwargs)


# httpx.AsyncClient.request = _patched_request


# def extract_json(text: str) -> str:
#     """
#     Extract JSON object from model output.
#     Handles markdown fences or extra text around JSON.
#     """
#     text = text.strip()

#     # Remove markdown fences
#     text = re.sub(r"^```json\s*", "", text, flags=re.IGNORECASE)
#     text = re.sub(r"^```\s*", "", text)
#     text = re.sub(r"\s*```$", "", text)

#     # Try direct parse first
#     try:
#         json.loads(text)
#         return text
#     except Exception:
#         pass

#     # Fallback: extract first JSON object
#     match = re.search(r"\{.*\}", text, re.DOTALL)
#     if match:
#         candidate = match.group(0)
#         json.loads(candidate)  # validate
#         return candidate

#     raise ValueError(f"Could not extract valid JSON from model output:\n{text}")


# def llm_client(message: str) -> str:
#     """
#     Uses Ollama local model through OpenAI-compatible API.
#     Make sure Ollama is running and gemma3:1b is pulled locally.
#     """
#     client = OpenAI(
#         base_url="http://localhost:11434/v1",
#         api_key="ollama"
#     )

#     completion = client.chat.completions.create(
#         model="gemma3:1b",
#         messages=[
#             {
#                 "role": "system",
#                 "content": (
#                     "You are an intelligent assistant. "
#                     "When asked to choose a tool, respond ONLY with valid JSON and nothing else."
#                 ),
#             },
#             {
#                 "role": "user",
#                 "content": message,
#             },
#         ],
#         temperature=0
#     )

#     result = completion.choices[0].message.content
#     return result or ""


# def get_prompt_to_identify_tool_and_arguments(query: str, tools) -> str:
#     """
#     Keep this close to the working reference code.
#     """
#     tools_description = "\n".join(
#         [f"{tool.name}: {tool.description}, {tool.inputSchema}" for tool in tools.tools]
#     )

#     return (
#         "You are a helpful assistant with access to these tools:\n\n"
#         f"{tools_description}\n\n"
#         "Choose the appropriate tool based on the user's question ONLY WHEN NEEDED.\n"
#         f"User's Question: {query}\n\n"
#         "IMPORTANT:\n"
#         "ONLY USE TOOL WHEN ABSOLUTELY NECESSARY. If the question can be answered without a tool, answer directly.\n\n"
#         "When you need to use a tool, you must ONLY respond with the exact JSON object format below, nothing else.\n"
#         "Keep all values as strings.\n\n"
#         "{\n"
#         '    "tool": "tool-name",\n'
#         '    "arguments": {\n'
#         '        "argument-name": "value"\n'
#         "    }\n"
#         "}\n\n"
#         "Example for Karachi time:\n"
#         '{\n'
#         '    "tool": "TimeTool",\n'
#         '    "arguments": {\n'
#         '        "input_timezone": "Asia/Karachi"\n'
#         "    }\n"
#         "}\n"
#     )


# def normalize_tool_call(tool_call: dict, query: str) -> dict:
#     """
#     Repair common bad outputs from small models like gemma3:1b.
#     Especially useful when the model echoes schema instead of a real value.
#     """
#     if not isinstance(tool_call, dict):
#         raise ValueError("Tool call must be a dictionary.")

#     tool_name = tool_call.get("tool")
#     arguments = tool_call.get("arguments", {})

#     if not tool_name or not isinstance(tool_name, str):
#         raise ValueError("Missing or invalid 'tool' field.")

#     if not isinstance(arguments, dict):
#         raise ValueError("'arguments' must be an object.")

#     fixed_arguments = {}

#     for key, value in arguments.items():
#         if isinstance(value, str):
#             fixed_arguments[key] = value
#             continue

#         if isinstance(value, dict):
#             # Fix common schema-echo issue from the model
#             if tool_name == "TimeTool" and key == "input_timezone":
#                 lower_query = query.lower()

#                 if "karachi" in lower_query:
#                     fixed_arguments[key] = "Asia/Karachi"
#                 elif "dubai" in lower_query:
#                     fixed_arguments[key] = "Asia/Dubai"
#                 elif "new york" in lower_query:
#                     fixed_arguments[key] = "America/New_York"
#                 elif "london" in lower_query:
#                     fixed_arguments[key] = "Europe/London"
#                 else:
#                     fixed_arguments[key] = "Asia/Karachi"
#                 continue

#             raise ValueError(
#                 f"Argument '{key}' is an object instead of a string: {value}"
#             )

#         raise ValueError(
#             f"Argument '{key}' has invalid type: {type(value).__name__}"
#         )

#     return {
#         "tool": tool_name,
#         "arguments": fixed_arguments
#     }


# async def sse_ops(query: str) -> Optional[str]:
#     sse_url = "http://localhost:8100/sse"

#     async with sse_client(url=sse_url) as (in_stream, out_stream):
#         async with ClientSession(in_stream, out_stream) as session:
#             info = await session.initialize()
#             logger.info(f"Connected to {info.serverInfo.name} v{info.serverInfo.version}")

#             tools = await session.list_tools()
#             logger.info(tools)

#             prompt = get_prompt_to_identify_tool_and_arguments(query, tools)
#             logger.info(f"Printing Prompt\n{prompt}")

#             response = llm_client(prompt)
#             logger.info(f"LLM raw response:\n{response}")

#             try:
#                 tool_call = json.loads(extract_json(response))
#                 tool_call = normalize_tool_call(tool_call, query)
#             except Exception as e:
#                 logger.error(f"Failed to parse/normalize model response as JSON: {e}")
#                 return f"Model did not return valid tool JSON.\nRaw response:\n{response}"

#             try:
#                 result = await session.call_tool(
#                     tool_call["tool"],
#                     arguments=tool_call["arguments"]
#                 )
#             except Exception as e:
#                 logger.error(f"Tool execution failed: {e}")
#                 return f"Error executing tool {tool_call['tool']}: {e}"

#             if not hasattr(result, "content") or not result.content:
#                 return "Tool executed successfully, but returned no content."

#             first_item = result.content[0]

#             if hasattr(first_item, "text"):
#                 logger.success(f"User query: {query}, Tool Response: {first_item.text}")
#                 return first_item.text

#             return str(first_item)


# async def main():
#     print("Chat Agent: Hello! How can I assist you today?")

#     while True:
#         user_input = input("You: ").strip()

#         if user_input.lower() in ["exit", "bye", "close"]:
#             print("See you later!")
#             break

#         try:
#             response = await sse_ops(user_input)
#             print("Response from Agent:", response)
#         except Exception as e:
#             logger.exception("Unexpected error occurred")
#             print(f"Unexpected error: {e}")


# if __name__ == "__main__":
#     asyncio.run(main())


















import asyncio
import json
import re
from typing import Optional, Any

import httpx
from dotenv import load_dotenv
from loguru import logger
from mcp import ClientSession
from mcp.client.sse import sse_client
from openai import OpenAI

load_dotenv()

# Patch AsyncClient to follow redirects automatically
_orig_request = httpx.AsyncClient.request


async def _patched_request(self, method, url, *args, **kwargs):
    kwargs.setdefault("follow_redirects", True)
    return await _orig_request(self, method, url, *args, **kwargs)


httpx.AsyncClient.request = _patched_request


def extract_json(text: str) -> str:
    """
    Extract a JSON object from model output.
    Handles markdown fences and extra text.
    """
    text = text.strip()

    # Remove markdown fences if present
    text = re.sub(r"^```json\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"^```\s*", "", text)
    text = re.sub(r"\s*```$", "", text)

    # Try direct parse first
    try:
        json.loads(text)
        return text
    except Exception:
        pass

    # Fallback: extract first JSON object
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if match:
        candidate = match.group(0)
        json.loads(candidate)  # validate
        return candidate

    raise ValueError(f"Could not extract valid JSON from model output:\n{text}")


def llm_client(message: str) -> str:
    """
    Uses Ollama local model through OpenAI-compatible API.
    """
    client = OpenAI(
        base_url="http://localhost:11434/v1",
        api_key="ollama"
    )

    completion = client.chat.completions.create(
        model="gemma3:1b",
        messages=[
            {
                "role": "system",
                "content": (
                    "You are an intelligent assistant. "
                    "Always respond ONLY with valid JSON and nothing else."
                ),
            },
            {
                "role": "user",
                "content": message,
            },
        ],
        temperature=0
    )

    result = completion.choices[0].message.content
    return result or ""


def build_tools_description(tools: Any) -> str:
    """
    Build a readable tool description for the prompt.
    """
    descriptions = []
    for tool in tools.tools:
        input_schema = tool.inputSchema or {}
        properties = input_schema.get("properties", {})
        arguments = ", ".join(properties.keys()) if properties else "None"

        descriptions.append(
            f"Tool: {tool.name}\n"
            f"Description: {tool.description}\n"
            f"Arguments: {arguments}\n"
        )

    return "\n".join(descriptions)


def get_prompt_to_identify_action(query: str, tools: Any) -> str:
    tools_description = build_tools_description(tools)

    return (
        "You are a helpful assistant with access to tools.\n\n"
        f"AVAILABLE TOOLS:\n{tools_description}\n\n"
        f"USER QUESTION: {query}\n\n"
        "Decide whether the user needs:\n"
        "1. A direct conversational reply, or\n"
        "2. A tool call.\n\n"
        "You must respond with ONLY one of these JSON formats.\n\n"
        "For a normal reply:\n"
        '{"type":"reply","response":"your response here"}\n\n'
        "For a tool call:\n"
        '{"type":"tool","tool":"tool-name","arguments":{"argument-name":"value"}}\n\n'
        "Rules:\n"
        "- Use type='reply' for greetings, small talk, or anything that does not require a tool.\n"
        "- Use type='tool' only when a tool is actually needed.\n"
        "- Keep all argument values as strings.\n"
        "- Do not return markdown.\n"
        "- Do not return explanations outside JSON.\n\n"
        "Example greeting:\n"
        '{"type":"reply","response":"Hello! How can I help you today?"}\n\n'
        "Example time query:\n"
        '{"type":"tool","tool":"TimeTool","arguments":{"input_timezone":"Asia/Karachi"}}\n'
    )


def normalize_tool_call(parsed: dict, query: str) -> dict:
    """
    Validate and repair malformed tool-call JSON.
    """
    if not isinstance(parsed, dict):
        raise ValueError("Parsed response must be a dictionary.")

    response_type = parsed.get("type")
    if response_type != "tool":
        raise ValueError("normalize_tool_call() expected a tool response.")

    tool_name = parsed.get("tool")
    arguments = parsed.get("arguments", {})

    if not tool_name or not isinstance(tool_name, str):
        raise ValueError("Missing or invalid 'tool' field.")

    if not isinstance(arguments, dict):
        raise ValueError("'arguments' must be an object.")

    fixed_arguments = {}

    for key, value in arguments.items():
        if isinstance(value, str):
            fixed_arguments[key] = value
            continue

        if isinstance(value, dict):
            # Fix common schema-echo issue from smaller models
            if tool_name == "TimeTool" and key == "input_timezone":
                lower_query = query.lower()

                if "karachi" in lower_query:
                    fixed_arguments[key] = "Asia/Karachi"
                elif "dubai" in lower_query:
                    fixed_arguments[key] = "Asia/Dubai"
                elif "new york" in lower_query:
                    fixed_arguments[key] = "America/New_York"
                elif "london" in lower_query:
                    fixed_arguments[key] = "Europe/London"
                else:
                    raise ValueError(
                        "Model returned an invalid timezone object and no city could be inferred from the query."
                    )
                continue

            raise ValueError(
                f"Argument '{key}' is an object instead of a string: {value}"
            )

        raise ValueError(
            f"Argument '{key}' has invalid type: {type(value).__name__}"
        )

    return {
        "type": "tool",
        "tool": tool_name,
        "arguments": fixed_arguments
    }


async def execute_tool(session: ClientSession, tool_call: dict) -> str:
    """
    Execute the selected tool and return its text response.
    """
    result = await session.call_tool(
        tool_call["tool"],
        arguments=tool_call["arguments"]
    )

    if not hasattr(result, "content") or not result.content:
        return "Tool executed successfully, but returned no content."

    first_item = result.content[0]

    if hasattr(first_item, "text"):
        return first_item.text

    return str(first_item)


async def sse_ops(query: str) -> str:
    sse_url = "http://localhost:8100/sse"

    async with sse_client(url=sse_url) as (in_stream, out_stream):
        async with ClientSession(in_stream, out_stream) as session:
            info = await session.initialize()
            logger.info(f"Connected to {info.serverInfo.name} v{info.serverInfo.version}")

            tools = await session.list_tools()
            logger.info(tools)

            prompt = get_prompt_to_identify_action(query, tools)
            logger.info(f"Prompt sent to LLM:\n{prompt}")

            raw_response = llm_client(prompt)
            logger.info(f"LLM raw response:\n{raw_response}")

            try:
                parsed = json.loads(extract_json(raw_response))
            except Exception as e:
                logger.error(f"Failed to parse model response: {e}")
                return f"Model did not return valid JSON.\nRaw response:\n{raw_response}"

            response_type = parsed.get("type")

            if response_type == "reply":
                response_text = parsed.get("response")
                if not isinstance(response_text, str) or not response_text.strip():
                    return "Model returned an invalid direct reply."
                return response_text

            if response_type == "tool":
                try:
                    tool_call = normalize_tool_call(parsed, query)
                except Exception as e:
                    logger.error(f"Failed to validate/normalize tool call: {e}")
                    return f"Invalid tool call from model: {e}"

                try:
                    tool_response = await execute_tool(session, tool_call)
                    logger.success(
                        f"User query: {query}, Tool: {tool_call['tool']}, Response: {tool_response}"
                    )
                    return tool_response
                except Exception as e:
                    logger.error(f"Tool execution failed: {e}")
                    return f"Error executing tool {tool_call['tool']}: {e}"

            return (
                "Model returned JSON, but 'type' was missing or invalid. "
                f"Raw parsed response: {parsed}"
            )


async def main():
    print("Chat Agent: Hello! How can I assist you today?")

    while True:
        user_input = input("You: ").strip()

        if user_input.lower() in ["exit", "bye", "close"]:
            print("See you later!")
            break

        try:
            response = await sse_ops(user_input)
            print("Response from Agent:", response)
        except Exception as e:
            logger.exception("Unexpected error occurred")
            print(f"Unexpected error: {e}")


if __name__ == "__main__":
    asyncio.run(main())