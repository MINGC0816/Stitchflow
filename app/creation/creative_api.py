"""HTTP routing for the creative workspace."""

from app.legacy.creative_service import estimate_speech


PREFIX = '/api/creative/'


class CreativeAPI:
    def __init__(self, store, service, runs):
        self.store, self.service, self.runs = store, service, runs

    def dispatch(self, method, path, query, body=None):
        relative = path.removeprefix(PREFIX)
        if method == 'GET':
            return 200, self.read(relative, query)
        if not isinstance(body, dict):
            raise ValueError('请求数据必须是对象。')
        return self.write(method, relative, body)

    def read(self, relative, query):
        def param(key, default=''):
            return query.get(key, [default])[0]

        if relative == 'options':
            return self.service.options()
        if relative == 'style-accounts':
            return {'items': self.service.list_style_accounts() if hasattr(self.service, 'list_style_accounts') else []}
        page, size = param('page', '1'), param('page_size', '20')
        parts = relative.split('/')
        if parts == ['sessions']:
            return self.store.list_sessions(scope=param('scope', 'all'), query=param('q'),
                                            page=page, page_size=size)
        if len(parts) < 2 or parts[0] != 'sessions':
            raise LookupError('创作接口不存在。')
        session_id, *rest = parts[1:]
        if not rest:
            return self.store.session(session_id)
        if rest == ['batches']:
            return self.store.batches(session_id, page, size)
        if len(rest) == 2 and rest[0] == 'batches':
            return self.store.batch(session_id, rest[1])
        if rest == ['tasks']:
            return self.runs.list(session_id, page, size)
        if len(rest) == 2 and rest[0] == 'tasks':
            return self.runs.get(session_id, rest[1])
        if len(rest) == 3 and rest[0] == 'tasks' and rest[2] == 'events':
            task, events = self.runs.events(session_id, rest[1])
            return {'task': task, 'items': events}
        if len(rest) >= 2 and rest[0] == 'drafts':
            draft_id = rest[1]
            if len(rest) == 2:
                return self.store.draft(session_id, draft_id)
            if rest[2:] == ['versions']:
                return self.store.history(session_id, draft_id, page, size)
            if rest[2:] == ['messages']:
                return self.store.messages(session_id, draft_id, page, size)
        raise LookupError('创作接口不存在。')

    def write(self, method, relative, body):
        if method == 'POST' and relative == 'sessions':
            return 201, self.service.create_session()
        if method == 'POST' and relative == 'config/parse':
            return 200, self.service.parse_brief(body.get('config'))
        if method == 'POST' and relative == 'config/preview' and hasattr(self.service,'preview'):
            return 200,self.service.preview(body.get('config'))
        parts_top = relative.split('/')
        if method == 'POST' and len(parts_top) == 3 and parts_top[0] == 'style-accounts' and parts_top[2] == 'learn':
            if not hasattr(self.service, 'learn_style_account'):
                raise LookupError('风格学习接口不可用。')
            return 200, {'item': self.service.learn_style_account(parts_top[1], force=bool(body.get('force')))}
        parts = relative.split('/')
        if len(parts) < 2 or parts[0] != 'sessions':
            raise LookupError('创作接口不存在。')
        session_id, *rest = parts[1:]
        if not rest:
            if method == 'PUT':
                return 200, self.store.update_session(session_id, body)
            if method == 'DELETE':
                return 200, self.store.delete_session(session_id)
        if rest == ['restore'] and method == 'POST':
            return 200, self.store.restore_session(session_id)
        if rest == ['config'] and method == 'PUT':
            return 200, self.service.update_config(session_id, body.get('values'), body.get('revision'))
        if rest == ['view'] and method == 'PUT':
            return 200, self.store.set_view(session_id, body.get('stage'),
                                            draft_id=body.get('draft_id'), batch_id=body.get('batch_id'))
        if rest == ['tasks'] and method == 'POST':
            return 202, self.runs.create(session_id, body.get('request_key'), body)
        if len(rest) == 3 and rest[0] == 'tasks' and rest[2] == 'retry' and method == 'POST':
            return 202, self.runs.retry(session_id, rest[1], body.get('request_key'))
        if len(rest) == 3 and rest[0] == 'drafts' and method == 'POST':
            draft_id, action = rest[1:]
            version_id = body.get('version_id')
            if action == 'versions':
                return 201, self.store.edit(session_id, draft_id, version_id,
                                            content=body.get('content'), estimate=estimate_speech)
            if action == 'restore' and isinstance(body.get('restore_version_id'), str):
                return 201, self.store.edit(session_id, draft_id, version_id,
                                            restore_id=body['restore_version_id'], estimate=estimate_speech)
            if action == 'final':
                return 200, self.store.finalize(session_id, draft_id, version_id)
        raise LookupError('创作接口不存在。')

