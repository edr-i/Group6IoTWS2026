#pragma once

namespace coap_server {
// The transport is intentionally not started until the project's Wi-Fi and
// Pi-only access-control settings are agreed and supplied.
void begin();
void poll();
} // namespace coap_server

