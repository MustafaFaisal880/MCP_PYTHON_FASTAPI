import datetime
import os
from zoneinfo import ZoneInfo
from fastapi import FastAPI

import requests
from starlette.applications import Starlette #ASGI Server
from starlette.routing import Route, Mount
import logging

from mcp.server.fastmcp import FastMCP
from mcp.server.sse import SseServerTransport

from dotenv import load_dotenv


from starlette.responses import Response

load_dotenv()

# Set up logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("mcp-server")


# Initialize the MCP server with your tools
mcp = FastMCP(
    name="Time SSE Server"
)


@mcp.tool()
def TimeTool(input_timezone):
    "Provides the current time for a given city's timezone like Asia/karachi, America/New_York etc. If no timezone is provided, it returns the local time."
    format = "%Y-%m-%d %H:%M:%S %Z%z"
    current_time = datetime.datetime.now()    
    if input_timezone:
        print("TimeZone", input_timezone)
        current_time =  current_time.astimezone(ZoneInfo(input_timezone))
    return f"The current time is {current_time}."

transport = SseServerTransport("/messages/")


# @mcp.tool()
# def weather_tool(location: str):
#     """Provides weather information for a given location"""

#     api_key = os.getenv("OPENWEATHERMAP_API_KEY")
#     if not api_key:
#         return "OPENWEATHERMAP_API_KEY is missing in environment variables."

#     url = "https://api.openweathermap.org/data/2.5/weather"
#     params = {
#         "q": location,
#         "appid": api_key,
#         "units": "metric"
#     }

#     try:
#         response = requests.get(url, params=params, timeout=10)
#         print("Status code:", response.status_code)
#         print("Raw response:", response.text)

#         response.raise_for_status()

#         data = response.json()

#         temp = data["main"]["temp"]
#         description = data["weather"][0]["description"]
#         return f"The weather in {location} is currently {description} with a temperature of {temp}°C."

#     except requests.exceptions.HTTPError:
#         return f"Weather API HTTP error {response.status_code}: {response.text}"
#     except requests.exceptions.RequestException as e:
#         return f"Weather API request failed: {e}"
#     except ValueError:
#         return f"Weather API did not return valid JSON. Raw response: {response.text}"
#     except Exception as e:
#         return f"Unexpected error in weather_tool: {e}"





async def handle_sse(request):
    # Prepare bidirectional streams over SSE
    async with transport.connect_sse(
        request.scope,
        request.receive,
        request._send
    ) as (in_stream, out_stream):
        # Run the MCP server: read JSON-RPC from in_stream, 
        # write replies to out_stream
        await mcp._mcp_server.run(
            in_stream,
            out_stream,
            mcp._mcp_server.create_initialization_options() # this function basically initializes the server and prepares the tool information to be sent to the client on connection. 
                                                            # You can customize it if you want to send additional info to the client on connection
        )
    return Response()

#Build a small Starlette app for the two MCP endpoints
#starlette is light weight ASGI framework that can be used to build the server and handle the SSE connections. 
# We mount the MCP server on the /sse endpoint and also provide a health check endpoint at /health.
sse_app = Starlette(
    routes=[
        Route("/sse", handle_sse, methods=["GET"]), #This is where cliebnt will connect to establish the persistent SSE connection.
        # Note the trailing slash to avoid 307 redirects
        Mount("/messages/", app=transport.handle_post_message) # This is where the clients send the Json-RPC messages after establishing the SSE connection
    ]
)


app = FastAPI()
app.mount("/", sse_app)

@app.get("/health")
def read_root():
    return {"message": "MCP SSE Server is running"}

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8100)