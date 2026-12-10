from pydantic import BaseModel, Field


class QueryRequest(BaseModel):
    title: str = Field(default="", description="Question text")
    options: str | None = Field(None, description="Options separated by \\n")
    type: str | None = Field(None, description="Question type: single/multiple/judgement/completion")
    question_type: str = Field("", description="Original platform type, e.g. cx:2 or 简答题")
    blank_count: int = Field(0, ge=0, le=100, description="Number of answer editors/blanks, if known")


class QueryData(BaseModel):
    question: str
    answer: str
    type: str = "unknown"
    answer_format: str = "text"


class QueryResponse(BaseModel):
    code: int
    data: QueryData | None = None
    msg: str = "success"


class StatsData(BaseModel):
    total: int
    hit_count: int
    miss_count: int


class StatsResponse(BaseModel):
    code: int = 0
    data: StatsData
    msg: str = "success"
