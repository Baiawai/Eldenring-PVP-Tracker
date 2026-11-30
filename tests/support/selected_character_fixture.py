"""Keep unrelated UI checks past character onboarding with one consistent ID."""


def selected_character(context):
    identity = '5a2f5355-3ff2-4b20-85a6-3f12742384c1'
    context.route('**/characters/status', lambda route: route.fulfill(json={
        'state': 'ready', 'requires_selection': False, 'legacy_association_required': False,
        'selected': {'id': identity, 'starting_class': 'samurai'}, 'characters': []}))
    context.route('**/character-data-scope-status', lambda route: route.fulfill(json={'supported': False}))

    def init(route):
        response = route.fetch()
        body = response.json()
        if response.ok and 'character_id' in body:
            body['character_id'] = identity
        route.fulfill(response=response, json=body)

    context.route('**/init?**', init)
