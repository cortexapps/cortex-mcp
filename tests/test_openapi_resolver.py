"""Tests for OpenAPI $ref resolver."""
import json

from src.utils.openapi_resolver import resolve_refs, resolve_refs_with_defs


class TestOpenAPIResolver:
    """Test suite for OpenAPI $ref resolver."""

    def test_resolve_simple_ref(self):
        """Test resolving a simple $ref to a schema."""
        spec = {
            "paths": {
                "/api/test": {
                    "post": {
                        "requestBody": {
                            "content": {
                                "application/json": {
                                    "schema": {"$ref": "#/components/schemas/TestSchema"}
                                }
                            }
                        }
                    }
                }
            },
            "components": {
                "schemas": {
                    "TestSchema": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "value": {"type": "integer"}
                        },
                        "required": ["name"]
                    }
                }
            }
        }

        resolved = resolve_refs(spec)

        # Check that the $ref was resolved
        schema = resolved["paths"]["/api/test"]["post"]["requestBody"]["content"]["application/json"]["schema"]
        assert "$ref" not in schema
        assert schema["type"] == "object"
        assert "name" in schema["properties"]
        assert "value" in schema["properties"]
        assert schema["required"] == ["name"]

    def test_resolve_nested_refs(self):
        """Test resolving nested $refs."""
        spec = {
            "paths": {
                "/api/test": {
                    "post": {
                        "requestBody": {
                            "content": {
                                "application/json": {
                                    "schema": {"$ref": "#/components/schemas/ParentSchema"}
                                }
                            }
                        }
                    }
                }
            },
            "components": {
                "schemas": {
                    "ParentSchema": {
                        "type": "object",
                        "properties": {
                            "child": {"$ref": "#/components/schemas/ChildSchema"}
                        }
                    },
                    "ChildSchema": {
                        "type": "object",
                        "properties": {
                            "data": {"type": "string"}
                        }
                    }
                }
            }
        }

        resolved = resolve_refs(spec)

        # Check that all $refs were resolved
        schema = resolved["paths"]["/api/test"]["post"]["requestBody"]["content"]["application/json"]["schema"]
        assert "$ref" not in json.dumps(schema)
        assert schema["properties"]["child"]["properties"]["data"]["type"] == "string"

    def test_resolve_circular_refs(self):
        """Test handling of circular references."""
        spec = {
            "paths": {
                "/api/test": {
                    "get": {
                        "responses": {
                            "200": {
                                "content": {
                                    "application/json": {
                                        "schema": {"$ref": "#/components/schemas/Node"}
                                    }
                                }
                            }
                        }
                    }
                }
            },
            "components": {
                "schemas": {
                    "Node": {
                        "type": "object",
                        "properties": {
                            "value": {"type": "string"},
                            "parent": {"$ref": "#/components/schemas/Node"}
                        }
                    }
                }
            }
        }

        # Should not raise an exception and should handle circular refs
        resolved = resolve_refs(spec)

        schema = resolved["paths"]["/api/test"]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
        assert schema["type"] == "object"
        assert "value" in schema["properties"]
        # The cycle is expanded once more, then cut with a placeholder instead of a $ref,
        # which FastMCP would turn into a dangling #/$defs pointer
        parent = schema["properties"]["parent"]
        assert "value" in parent["properties"]
        assert parent["properties"]["parent"] == {"type": "object"}
        assert "$ref" not in json.dumps(schema)

    def test_resolve_polymorphic_refs(self):
        """Test the parent/subtype cycle springdoc emits for polymorphic types."""
        spec = {
            "paths": {
                "/api/test": {
                    "post": {
                        "requestBody": {
                            "content": {
                                "application/json": {
                                    "schema": {"$ref": "#/components/schemas/Action"}
                                }
                            }
                        }
                    }
                }
            },
            "components": {
                "schemas": {
                    "Action": {
                        "required": ["type"],
                        "type": "object",
                        "properties": {"type": {"type": "string"}},
                        "discriminator": {"propertyName": "type"},
                        "oneOf": [
                            {"$ref": "#/components/schemas/Action.JQ"},
                            {"$ref": "#/components/schemas/Action.HTTP"},
                        ],
                    },
                    "Action.JQ": {
                        "type": "object",
                        "allOf": [
                            {"$ref": "#/components/schemas/Action"},
                            {"type": "object", "properties": {"expression": {"type": "string"}}},
                        ],
                    },
                    "Action.HTTP": {
                        "type": "object",
                        "allOf": [
                            {"$ref": "#/components/schemas/Action"},
                            {"type": "object", "properties": {"url": {"type": "string"}}},
                        ],
                    },
                }
            },
        }

        resolved = resolve_refs(spec)

        schema = resolved["paths"]["/api/test"]["post"]["requestBody"]["content"]["application/json"]["schema"]
        assert "$ref" not in json.dumps(schema)
        # The parent states the inherited fields once, so its subtypes list only their own
        assert schema["properties"]["type"] == {"type": "string"}
        assert schema["required"] == ["type"]
        assert schema["oneOf"] == [
            {
                "type": "object",
                "allOf": [{"type": "object", "properties": {"expression": {"type": "string"}}}],
            },
            {
                "type": "object",
                "allOf": [{"type": "object", "properties": {"url": {"type": "string"}}}],
            },
        ]

    @staticmethod
    def _resolved_body(name, schemas):
        """Resolve a spec whose one request body is schema `name`, and return that body."""
        ref = {"$ref": f"#/components/schemas/{name}"}
        body = {"content": {"application/json": {"schema": ref}}}
        spec = {
            "paths": {"/api/test": {"post": {"requestBody": body}}},
            "components": {"schemas": schemas},
        }
        resolved = resolve_refs(spec)["paths"]["/api/test"]["post"]["requestBody"]
        return resolved["content"]["application/json"]["schema"]

    JQ_OWN = {"type": "object", "properties": {"expression": {"type": "string"}}}
    JQ = {"type": "object", "allOf": [{"$ref": "#/components/schemas/Action"}, JQ_OWN]}

    def test_resolve_subtype_referenced_directly(self):
        """Test that a subtype reached without its parent keeps the fields it inherits."""
        schema = self._resolved_body("Action.JQ", {
            "Action": {
                "required": ["type"],
                "type": "object",
                "properties": {"type": {"type": "string"}},
                "oneOf": [{"$ref": "#/components/schemas/Action.JQ"}],
            },
            "Action.JQ": self.JQ,
        })

        assert "$ref" not in json.dumps(schema)
        parent, own = schema["allOf"]
        assert parent["properties"]["type"] == {"type": "string"}
        assert parent["required"] == ["type"]
        assert own == self.JQ_OWN

    def test_resolve_subtype_listed_inside_a_property(self):
        """Test that a subtype listed by a property, not by its parent, keeps the parent's fields."""
        schema = self._resolved_body("Action", {
            "Action": {
                "type": "object",
                "properties": {
                    "type": {"type": "string"},
                    "next": {"oneOf": [{"$ref": "#/components/schemas/Action.JQ"}]},
                },
            },
            "Action.JQ": self.JQ,
        })

        parent, own = schema["properties"]["next"]["oneOf"][0]["allOf"]
        assert parent["properties"]["type"] == {"type": "string"}
        assert own == self.JQ_OWN

    def test_resolve_subtype_keeps_what_its_parent_does_not_state(self):
        """Test that only the listing parent is dropped from a subtype's allOf."""
        audited = {"type": "object", "properties": {"createdBy": {"type": "string"}}}
        schema = self._resolved_body("Action", {
            "Action": {
                "type": "object",
                "properties": {"type": {"type": "string"}},
                "anyOf": [{"$ref": "#/components/schemas/Action.JQ"}],
            },
            "Audited": audited,
            "Action.JQ": {
                "allOf": [
                    {"$ref": "#/components/schemas/Action"},
                    {"$ref": "#/components/schemas/Audited"},
                    self.JQ_OWN,
                ],
            },
        })

        assert schema["anyOf"] == [{"allOf": [audited, self.JQ_OWN]}]

    def test_resolve_subtype_with_nothing_of_its_own(self):
        """Test that a subtype adding no fields is left without an empty allOf."""
        schema = self._resolved_body("Action", {
            "Action": {
                "type": "object",
                "properties": {"type": {"type": "string"}},
                "anyOf": [{"$ref": "#/components/schemas/Action.Noop"}],
            },
            "Action.Noop": {
                "title": "NOOP",
                "type": "object",
                "allOf": [{"$ref": "#/components/schemas/Action"}],
            },
        })

        assert schema["anyOf"] == [{"title": "NOOP", "type": "object"}]

    def test_resolve_refs_in_arrays(self):
        """Test resolving $refs inside arrays."""
        spec = {
            "paths": {
                "/api/test": {
                    "post": {
                        "requestBody": {
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "type": "array",
                                        "items": {"$ref": "#/components/schemas/Item"}
                                    }
                                }
                            }
                        }
                    }
                }
            },
            "components": {
                "schemas": {
                    "Item": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "integer"},
                            "name": {"type": "string"}
                        }
                    }
                }
            }
        }

        resolved = resolve_refs(spec)

        schema = resolved["paths"]["/api/test"]["post"]["requestBody"]["content"]["application/json"]["schema"]
        assert schema["type"] == "array"
        assert "$ref" not in schema["items"]
        assert schema["items"]["properties"]["id"]["type"] == "integer"

    def test_preserve_non_schema_refs(self):
        """Test that non-schema $refs are preserved."""
        spec = {
            "paths": {
                "/api/test": {
                    "get": {
                        "parameters": [
                            {"$ref": "#/components/parameters/CommonParam"}
                        ]
                    }
                }
            },
            "components": {
                "parameters": {
                    "CommonParam": {
                        "name": "test",
                        "in": "query",
                        "schema": {"type": "string"}
                    }
                }
            }
        }

        resolved = resolve_refs(spec)

        # Non-schema refs should be preserved
        param_ref = resolved["paths"]["/api/test"]["get"]["parameters"][0]
        assert param_ref == {"$ref": "#/components/parameters/CommonParam"}

    def test_resolve_refs_with_defs(self):
        """Test the alternative approach using $defs."""
        spec = {
            "paths": {
                "/api/test": {
                    "post": {
                        "requestBody": {
                            "content": {
                                "application/json": {
                                    "schema": {"$ref": "#/components/schemas/TestSchema"}
                                }
                            }
                        }
                    }
                }
            },
            "components": {
                "schemas": {
                    "TestSchema": {
                        "type": "object",
                        "properties": {"name": {"type": "string"}}
                    }
                }
            }
        }

        resolved = resolve_refs_with_defs(spec)

        # Should have $defs section
        assert "$defs" in resolved
        assert "TestSchema" in resolved["$defs"]

        # Refs should be transformed to JSON Schema format
        schema_ref = resolved["paths"]["/api/test"]["post"]["requestBody"]["content"]["application/json"]["schema"]
        assert schema_ref["$ref"] == "#/$defs/TestSchema"

    def test_no_components_section(self):
        """Test handling when components section is missing."""
        spec = {
            "paths": {
                "/api/test": {
                    "get": {
                        "responses": {
                            "200": {
                                "description": "OK"
                            }
                        }
                    }
                }
            }
        }

        # Should not raise an exception
        resolved = resolve_refs(spec)
        assert resolved == spec

    def test_original_spec_unchanged(self):
        """Test that the original spec is not modified."""
        spec = {
            "paths": {
                "/api/test": {
                    "post": {
                        "requestBody": {
                            "content": {
                                "application/json": {
                                    "schema": {"$ref": "#/components/schemas/TestSchema"}
                                }
                            }
                        }
                    }
                }
            },
            "components": {
                "schemas": {
                    "TestSchema": {"type": "object"}
                }
            }
        }

        original_json = json.dumps(spec, sort_keys=True)
        resolve_refs(spec)

        # Original should be unchanged
        assert json.dumps(spec, sort_keys=True) == original_json
