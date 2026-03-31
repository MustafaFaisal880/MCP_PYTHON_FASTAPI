from mcp.server.fastmcp import FastMCP
from loguru import logger
import random

mcp = FastMCP("BMI Server")

logger.info(f"Starting server {mcp.name}")

@mcp.tool()
def calculate_bmi(weight_kg: float, height_m: float) -> dict:
    """
    Calculate BMI given weight in kg and height in meters.
    """
    logger.info("Client is running the calculate_bmi tool")

    bmi = weight_kg / (height_m ** 2)
    return {"result": bmi}

@mcp.tool()
def roll_dice() -> float:
    """
    Roll a standard 6-sided dice and return the result.
    """
    logger.info("Client is running the roll_dice tool")

    result = random.randint(1, 6)

    return result

if __name__ == "__main__":
    mcp.run(transport="stdio")