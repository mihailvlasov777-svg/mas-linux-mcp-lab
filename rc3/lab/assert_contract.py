"""Strict schema and payload checks; no SDK import."""
from jsonschema import validate


def expected(name, build):
    value = dict(synthetic_only=True, production='NO_GO', model_calls=0, build=build)
    if name == 'mas_lab_cpl':
        value.update(cost=100, leads=4, cpl=25.0)
    elif name != 'mas_lab_health':
        raise ValueError('UNKNOWN_TOOL')
    return value


def check_schema(test, tool, build):
    value = expected(tool['name'], build)
    schema = tool.get('outputSchema')
    test.assertIsInstance(schema, dict, 'OUTPUT_SCHEMA_MISSING')
    test.assertEqual(set(schema.get('properties', {})), set(value))
    test.assertEqual(set(schema.get('required', [])), set(value))
    test.assertIs(schema.get('additionalProperties'), False)
    validate(value, schema)
    return schema


def check_result(test, out, schema, name, build):
    test.assertFalse(out.get('isError', False))
    test.assertIn('structuredContent', out, 'STRUCTURED_CONTENT_MISSING')
    value = out['structuredContent']
    validate(value, schema)
    test.assertEqual(value, expected(name, build))
    return value
