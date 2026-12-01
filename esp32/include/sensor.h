#pragma once

namespace sensor {

    struct Measurements
    {
        float voltage;
        float current;
        float power;
    };
    
    bool begin();
    Measurements read();
}