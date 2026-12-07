"""Routes for source-grounded adaptive teaching content."""

from fastapi import APIRouter

from src.content.schemas import ContentGenerationRequest, ContentGenerationResponse
from src.content.service import AdaptiveContentService


router = APIRouter(tags=["Adaptive teaching content"])
content_service = AdaptiveContentService()


@router.post("/content/generate", response_model=ContentGenerationResponse)
def generate_content(request: ContentGenerationRequest) -> ContentGenerationResponse:
    """Generate deterministic teaching content from provided source text."""
    return content_service.generate(request)
