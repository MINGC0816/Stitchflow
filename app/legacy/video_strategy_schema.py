"""Strict JSON Schema for model-produced video strategy cards.

The model returns the seven V1 strategy fields. ``support_count`` is computed
from the de-duplicated source IDs by the application after validation.
"""

from __future__ import annotations


def response_format() -> dict:
    """Return an OpenAI Chat Completions strict ``json_schema`` format."""
    string = {"type": "string"}
    string_array = {"type": "array", "items": string}

    def object_schema(properties: dict) -> dict:
        return {
            "type": "object",
            "properties": properties,
            "required": list(properties),
            "additionalProperties": False,
        }

    enum_reference = object_schema({"dimension": string, "value": string})
    example = object_schema({
        "card_id": string,
        "sequence_order": {"type": "integer"},
        "text": string,
    })
    flow_stage = object_schema({
        "order": {"type": "integer"},
        "function": string,
        "goal": string,
        "techniques": string_array,
        "visual_suggestions": {
            "type": "array",
            "items": enum_reference,
        },
    })
    relation = object_schema({
        "relation_type": string,
        "source": string,
        "target": string,
        "source_card_ids": string_array,
    })
    applicability = object_schema({
        "focus_tags": {"type": "array", "items": object_schema({"tag_id": string})},
        "required": {"type": "array", "items": enum_reference},
        "preferred": {"type": "array", "items": enum_reference},
    })
    strategy = object_schema({
        "name": string,
        "categories": object_schema({
            "level1": string,
            "level2": string_array,
        }),
        "applicability": applicability,
        "core_logic": string,
        "flow": {"type": "array", "items": flow_stage},
        "key_relations": {"type": "array", "items": relation},
        # support_count is deliberately absent: it is application-computed.
        "evidence": object_schema({
            "source_card_ids": string_array,
            "examples": {"type": "array", "items": example},
        }),
    })
    schema = object_schema({
        "strategies": {"type": "array", "items": strategy},
    })
    return {
        "type": "json_schema",
        "json_schema": {
            "name": "video_strategy_v1",
            "strict": True,
            "schema": schema,
        },
    }
