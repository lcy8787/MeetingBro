"""Wire responses for tests. The server supplies segment IDs and verbatim quotes."""
def summary_response(text, title="Summary", excerpt=1):
    return dict(schema_version='2.0', archetype='meeting_decision', theme='slate_minimal',
                meta=dict(icon='', category='', title=title, lead=''),
                parts=[dict(part_number=1, part_id='topic', part_title=title, blocks=[
                    dict(type='callout_quote', headline='', label='', body=text, variant='neutral',
                         source_refs=[dict(excerpt_id=excerpt)])])])
