"""Document TLS uses the same verified trust selection as provider requests."""
import ssl
from io import BytesIO
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.request import HTTPSHandler
from v3.source_gateway import FrozenSourceGateway, SourceGatewayError, _NoRedirect


class SourceGatewayTLSTests(unittest.TestCase):
    def gateway(self):
        gateway=object.__new__(FrozenSourceGateway)
        gateway.allow_network=True
        return gateway

    def test_verified_context_is_installed_on_actual_https_handler(self):
        context=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        response=Mock();response.url='https://public.example/document'
        response.headers.get_content_type.return_value='text/plain';response.read.return_value=b'fixture'
        response.__enter__=Mock(return_value=response);response.__exit__=Mock(return_value=False)
        opener=Mock();opener.open.return_value=response
        with patch('v3.providers._verified_ssl_context',return_value=context) as trust, \
             patch('v3.source_gateway.socket.getaddrinfo',return_value=[(None,None,None,None,('8.8.8.8',443))]), \
             patch('v3.source_gateway.build_opener',return_value=opener) as build:
            result=self.gateway()._network_fetch(response.url,123,5)
        trust.assert_called_once_with()
        handlers=build.call_args.args
        self.assertTrue(any(isinstance(handler,_NoRedirect) for handler in handlers))
        https=next(handler for handler in handlers if isinstance(handler,HTTPSHandler))
        self.assertIs(https._context,context)
        self.assertEqual(context.verify_mode,ssl.CERT_REQUIRED);self.assertTrue(context.check_hostname)
        self.assertEqual(result['body'],b'fixture');response.read.assert_called_once_with(124)

    def test_insecure_context_is_rejected_before_dns_or_http(self):
        context=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname=False;context.verify_mode=ssl.CERT_NONE
        with patch('v3.providers._verified_ssl_context',return_value=context), \
             patch('v3.source_gateway.socket.getaddrinfo') as dns, \
             patch('v3.source_gateway.build_opener') as build:
            with self.assertRaisesRegex(SourceGatewayError,'Verified TLS'):
                self.gateway()._network_fetch('https://public.example/document',123,5)
        dns.assert_not_called();build.assert_not_called()

    def test_private_resolution_remains_blocked(self):
        context=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        with patch('v3.providers._verified_ssl_context',return_value=context), \
             patch('v3.source_gateway.socket.getaddrinfo',return_value=[(None,None,None,None,('127.0.0.1',443))]), \
             patch('v3.source_gateway.build_opener') as build:
            with self.assertRaisesRegex(SourceGatewayError,'Non-public'):
                self.gateway()._network_fetch('https://public.example/document',123,5)
        build.assert_not_called()

    def test_redirect_is_returned_for_separate_gateway_screening(self):
        context=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        error=HTTPError('https://public.example/document',302,'redirect',{'Location':'https://other.example/doc'},BytesIO())
        opener=Mock();opener.open.side_effect=error
        with patch('v3.providers._verified_ssl_context',return_value=context), \
             patch('v3.source_gateway.socket.getaddrinfo',return_value=[(None,None,None,None,('8.8.8.8',443))]), \
             patch('v3.source_gateway.build_opener',return_value=opener):
            result=self.gateway()._network_fetch('https://public.example/document',123,5)
        self.assertEqual(result,{'redirect':'https://other.example/doc'})
        opener.open.assert_called_once()

if __name__=='__main__':unittest.main()
