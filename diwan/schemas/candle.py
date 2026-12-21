from pydantic import BaseModel, ConfigDict

class Candle(BaseModel):
    model_config = ConfigDict(frozen=True)

    t: int  # candle open time, UTC epoch seconds
    o: float
    h: float
    l: float
    c: float
    v: int
