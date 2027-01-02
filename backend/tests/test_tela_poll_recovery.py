from app.adapters.tela import TelaError
from app.db.models import TelaJob
from app.services import tela


def test_poll_timeout_preserves_progress_and_clears_on_recovery(client, db_session_factory, monkeypatch):
    pid = client.post('/api/v1/projects', json={'name': '进度恢复'}).json()['id']
    sid = client.post(f'/api/v1/projects/{pid}/shots', json={'order_index': 0, 'start_ms': 0, 'duration_ms': 3000, 'action': '测试'}).json()['id']
    with db_session_factory() as db:
        job = TelaJob(project_id=pid, shot_id=sid, remote_video_id='vid_1', status='running', progress=42,
                      error_message='查询 tela 任务进度失败：timed out')
        db.add(job)
        db.commit()
        jid = job.id

    class FakeClient:
        closed = False

        def get_video(self, video_id):
            assert video_id == 'vid_1'
            raise TelaError('无法连接 tela 服务：timed out')

        def close(self):
            self.closed = True

    failing = FakeClient()
    monkeypatch.setattr(tela, 'get_client', lambda *args, **kwargs: failing)
    response = client.get(f'/api/v1/tela/jobs/{jid}').json()
    assert response['status'] == 'running' and response['progress'] == 42
    assert response['error_message'] is None and '自动重试' in response['poll_warning']
    assert failing.closed

    recovered = FakeClient()
    recovered.get_video = lambda _: {'status': 'in_progress', 'progress': 65}
    monkeypatch.setattr(tela, 'get_client', lambda *args, **kwargs: recovered)
    response = client.get(f'/api/v1/tela/jobs/{jid}').json()
    assert response['status'] == 'running' and response['progress'] == 65
    assert response['error_message'] is None and response['poll_warning'] is None
    assert recovered.closed


def test_completed_video_download_timeout_is_retried(client, db_session_factory, monkeypatch, tmp_path):
    pid = client.post('/api/v1/projects', json={'name': '下载重试'}).json()['id']
    sid = client.post(f'/api/v1/projects/{pid}/shots', json={'order_index': 0, 'start_ms': 0, 'duration_ms': 3000, 'action': '测试'}).json()['id']
    with db_session_factory() as db:
        job = TelaJob(project_id=pid, shot_id=sid, remote_video_id='vid_2', status='running', progress=99, output_dir=str(tmp_path))
        db.add(job)
        db.commit()
        jid = job.id

    class FakeClient:
        def get_video(self, _):
            return {'status': 'completed', 'progress': 100}

        def download_content(self, _):
            raise TelaError('timed out')

        def delete_video(self, _):
            pass

        def close(self):
            pass

    fake = FakeClient()
    monkeypatch.setattr(tela, 'get_client', lambda *args, **kwargs: fake)
    response = client.get(f'/api/v1/tela/jobs/{jid}').json()
    assert response['status'] == 'running' and '下载' in response['poll_warning']
    fake.download_content = lambda _: b'video'
    response = client.get(f'/api/v1/tela/jobs/{jid}').json()
    assert response['status'] == 'succeeded' and response['poll_warning'] is None
    assert (tmp_path / response['result_files'][0]['filename']).read_bytes() == b'video'
