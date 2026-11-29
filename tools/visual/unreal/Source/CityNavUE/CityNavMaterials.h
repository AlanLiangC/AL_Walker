#pragma once

#include "CoreMinimal.h"
#include "UObject/StrongObjectPtr.h"

class AUsdStageActor;
class FJsonObject;
class UMaterial;
class UMaterialInstanceDynamic;
class UTexture2D;
class UTexture;

// Masters are built once; all street surfaces share their compiled shaders.
class FCityNavMaterials
{
public:
    void Apply(AUsdStageActor* Stage, const FJsonObject& Options);
    void UpdateStreaming();
    void WarmStreaming();
    UMaterialInstanceDynamic* CreateWeather(UObject* Outer, bool bSnow, float Wind, const FVector& Size);

private:
    void TrackTexture(UTexture* Texture);
    TStrongObjectPtr<UMaterial> Foliage;
    TStrongObjectPtr<UMaterial> Paving;
    TStrongObjectPtr<UMaterial> Facade;
    TStrongObjectPtr<UMaterial> Glass;
    TStrongObjectPtr<UMaterial> SnowSurface;
    TStrongObjectPtr<UMaterial> Interiors;
    TStrongObjectPtr<UMaterial> Weather;
    TArray<TWeakObjectPtr<UTexture2D>> DetailTextures;
};
