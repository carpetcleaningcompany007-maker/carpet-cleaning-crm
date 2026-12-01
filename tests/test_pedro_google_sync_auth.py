from unittest.mock import patch

from pedro_workspace.website_sync import authorized_google_identity


def test_google_sync_requires_matching_verified_identity():
    env = {'PEDRO_SYNC_GOOGLE_AUDIENCE': 'expected-client', 'PEDRO_SYNC_GOOGLE_SUBJECT': 'expected-user'}
    with patch.dict('os.environ', env, clear=True), patch('google.oauth2.id_token.verify_oauth2_token') as verify:
        verify.return_value = {'sub': 'expected-user'}
        assert authorized_google_identity('Bearer valid-token')
        assert verify.call_args.kwargs['audience'] == 'expected-client'
        verify.return_value = {'sub': 'different-user'}
        assert not authorized_google_identity('Bearer valid-token')
        verify.side_effect = ValueError('invalid token')
        assert not authorized_google_identity('Bearer invalid-token')
        assert not authorized_google_identity('not-a-bearer-token')


def test_google_sync_is_disabled_without_configuration():
    with patch.dict('os.environ', {}, clear=True):
        assert not authorized_google_identity('Bearer valid-token')
