#pragma once

namespace sensor {

    struct Measurements
    {
        float voltage;
        float current;
        float power;
    };
    
    float getEnergy();
    void updateEnergy(const Measurements& data, float deltatime);

    bool begin();
    Measurements read();
}