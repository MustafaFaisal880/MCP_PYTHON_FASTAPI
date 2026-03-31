# import asyncio
# import json
# from typing import Optional
# from mcp import ClientSession
# from mcp.client.sse import sse_client
# from openai import OpenAI
# import mcp.client.sse as _sse_mod
# from httpx import AsyncClient as _BaseAsyncClient
# from loguru import logger

# from dotenv import load_dotenv

# load_dotenv()  # load environment variables from .env

# import httpx
# _orig_request = httpx.AsyncClient.request

# async def _patched_request(self, method, url, *args, **kwargs):
#     # ensure follow_redirects is set so 307 → /messages/ works
#     kwargs.setdefault("follow_redirects", True)
#     return await _orig_request(self, method, url, *args, **kwargs)

# httpx.AsyncClient.request = _patched_request
# def llm_client(message: str):
#     client = OpenAI()

#     completion = client.chat.completions.create(
#         model="gpt-4o-mini",
#         messages=[
#             {"role": "system", "content": "You are an intelligent Assistant. You will execute tasks as instructed"},
#             {
#                 "role": "user",
#                 "content": message,
#             },
#         ],
#     )

#     result = completion.choices[0].message.content
#     return result



# def get_prompt_to_identify_tool_and_arguements(query, tools):
#     tools_description = "\n".join([f"{tool.name}: {tool.description}, {tool.inputSchema}" for tool in tools.tools])
#     return  ("You are a helpful assistant with access to these tools:\n\n"
#                 f"{tools_description}\n"
#                 "Choose the appropriate tool based on the user's question. \n"
#                 f"User's Question: {query}\n"                
#                 "If no tool is needed, reply directly.\n\n"
#                 "IMPORTANT: When you need to use a tool, you must ONLY respond with "                
#                 "the exact JSON object format below, nothing else:\n"
#                 "Keep the values in str "
#                 "{\n"
#                 '    "tool": "tool-name",\n'
#                 '    "arguments": {\n'
#                 '        "argument-name": "value"\n'
#                 "    }\n"
#                 "}\n\n")
    


# async def main(query:str):
#     sse_url = "http://localhost:8100/sse"

#     # 1) Open SSE → yields (in_stream, out_stream)
#     async with sse_client(url=sse_url) as (in_stream, out_stream):
#         # 2) Create an MCP session over those streams
#         async with ClientSession(in_stream, out_stream) as session:
#             # 3) Initialize
#             info = await session.initialize()
#             logger.info(f"Connected to {info.serverInfo.name} v{info.serverInfo.version}")

#             # 4) List tools
#             tools = (await session.list_tools())
#             logger.info(tools)            
            
#             prompt = get_prompt_to_identify_tool_and_arguements(query,tools)
#             logger.info(f"Printing Prompt \n {prompt}")
            
#             response = llm_client(prompt)
#             print(response)
            
#             tool_call = json.loads(response)
                        
#             result = await session.call_tool(tool_call["tool"], arguments=tool_call["arguments"])
#             logger.success(f"User query: {query}, Tool Response: {result.content[0].text}")

            

# if __name__ == "__main__":
    
#     queries = ["What is the time in Bengaluru?", "What is the weather like right now in Dubai?"]
#     for query in queries:
#         asyncio.run(main(query))






import asyncio
import json
import re
from typing import Optional
from mcp import ClientSession
from mcp.client.sse import sse_client
from openai import OpenAI
import mcp.client.sse as _sse_mod
from httpx import AsyncClient as _BaseAsyncClient
from loguru import logger
from dotenv import load_dotenv

load_dotenv()  # load environment variables from .env

import httpx
_orig_request = httpx.AsyncClient.request


async def _patched_request(self, method, url, *args, **kwargs):
    # ensure follow_redirects is set so 307 → /messages/ works
    kwargs.setdefault("follow_redirects", True)
    return await _orig_request(self, method, url, *args, **kwargs)


httpx.AsyncClient.request = _patched_request


def extract_json(text: str) -> str:
    """
    Extract JSON object from model output.
    Handles cases where the model wraps JSON in markdown fences or adds extra text.
    """
    text = text.strip()

    # Remove markdown code fences if present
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


def llm_client(message: str):
    """
    Uses Ollama local model through OpenAI-compatible API.
    Make sure Ollama is running and gemma3:1b is pulled locally.
    """
    client = OpenAI(
        base_url="http://localhost:11434/v1",
        api_key="ollama"  # required dummy value for OpenAI client
    )

    completion = client.chat.completions.create(
        model="gemma3:1b",
        messages=[
            {
                "role": "system",
                "content": (
                    "You are an intelligent assistant. "
                    "You will execute tasks as instructed. "
                    "When asked to choose a tool, respond ONLY with valid JSON and nothing else."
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
    return result


def get_prompt_to_identify_tool_and_arguements(query, tools):
    tools_description = "\n".join(
        [f"{tool.name}: {tool.description}, {tool.inputSchema}" for tool in tools.tools]
    )

    return (
        "You are a helpful assistant with access to these tools:\n\n"
        f"{tools_description}\n\n"
        "Choose the appropriate tool based on the user's question.\n"
        f"User's Question: {query}\n\n"
        "If no tool is needed, reply directly.\n\n"
        "IMPORTANT:\n"
        "When you need to use a tool, you must ONLY respond with the exact JSON object format below, nothing else.\n"
        "Keep all values as strings.\n\n"
        "{\n"
        '    "tool": "tool-name",\n'
        '    "arguments": {\n'
        '        "argument-name": "value"\n'
        "    }\n"
        "}\n"
    )


async def main(query: str):
    sse_url = "http://localhost:8100/sse"

    # 1) Open SSE → yields (in_stream, out_stream)
    async with sse_client(url=sse_url) as (in_stream, out_stream):
        # 2) Create an MCP session over those streams
        async with ClientSession(in_stream, out_stream) as session:
            # 3) Initialize
            info = await session.initialize()
            logger.info(f"Connected to {info.serverInfo.name} v{info.serverInfo.version}")

            # 4) List tools
            tools = await session.list_tools()
            logger.info(tools)

            prompt = get_prompt_to_identify_tool_and_arguements(query, tools)
            logger.info(f"Printing Prompt \n{prompt}")

            response = llm_client(prompt)
            logger.info(f"LLM raw response:\n{response}")

            try:
                tool_call = json.loads(extract_json(response))
            except Exception as e:
                logger.error(f"Failed to parse model response as JSON: {e}")
                print("Model did not return valid tool JSON:")
                print(response)
                return

            result = await session.call_tool(
                tool_call["tool"],
                arguments=tool_call["arguments"]
            )

            logger.success(f"User query: {query}, Tool Response: {result.content[0].text}")
            print(result.content[0].text)


if __name__ == "__main__":
    queries = [
        "What is the time in karachi?",
        "What is the weather like right now in Dubai?"
    ]

    for query in queries:
        asyncio.run(main(query))