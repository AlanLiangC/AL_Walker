#pragma once

#include "CoreMinimal.h"
#include "UObject/StrongObjectPtr.h"

class AUsdStageActor;
class FJsonObject;
class UMaterial;
class UMaterialInstanceDynamic;
class UTexture2D;
class UTextureCube;
class UTexture;

// Masters are built once; all street surfaces share their compiled shaders.
class FCityNavMaterials
{
public:
    void Apply(AUsdStageActor* Stage, const FJsonObject& Options);
    void UpdateStreaming();
    void WarmStreaming();
    void UpdateTime(double Seconds);
    UMaterialInstanceDynamic* CreateWeather(UObject* Outer, bool bSnow, float Wind, const FVector& Size, float RainGlow);
    UMaterialInstanceDynamic* CreateSkyDome(UObject* Outer, UTextureCube* Cubemap);

private:
    void TrackTexture(UTexture* Texture);
    TStrongObjectPtr<UMaterial> Foliage;
    TStrongObjectPtr<UMaterial> Paving;
    TStrongObjectPtr<UMaterial> Grass;
    TStrongObjectPtr<UMaterial> Water;
    TStrongObjectPtr<UMaterial> Facade;
    TStrongObjectPtr<UMaterial> UrbanWall;
    TStrongObjectPtr<UMaterial> Glass;
    TStrongObjectPtr<UMaterial> SnowSurface;
    TStrongObjectPtr<UMaterial> Interiors;
    TStrongObjectPtr<UMaterial> LampGlow;
    TStrongObjectPtr<UMaterial> Weather;
    TStrongObjectPtr<UMaterial> SkyDome;
    TArray<TWeakObjectPtr<UTexture2D>> DetailTextures;
    TArray<TWeakObjectPtr<UMaterialInstanceDynamic>> AnimatedMaterials;
};
