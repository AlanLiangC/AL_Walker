#include "AssetCompilingManager.h"
#include "CityNavMaterials.h"
#include "Components/DirectionalLightComponent.h"
#include "Components/ExponentialHeightFogComponent.h"
#include "Components/InstancedStaticMeshComponent.h"
#include "Components/PointLightComponent.h"
#include "Components/SceneCaptureComponent2D.h"
#include "Components/SkyAtmosphereComponent.h"
#include "Components/SkyLightComponent.h"
#include "Components/SpotLightComponent.h"
#include "Components/StaticMeshComponent.h"
#include "Containers/Ticker.h"
#include "ContentStreaming.h"
#include "Dom/JsonObject.h"
#include "Editor.h"
#include "Editor/EditorPerformanceSettings.h"
#include "EditorViewportClient.h"
#include "Engine/DirectionalLight.h"
#include "Engine/ExponentialHeightFog.h"
#include "Engine/PointLight.h"
#include "Engine/SceneCapture2D.h"
#include "Engine/SkyLight.h"
#include "Engine/SpotLight.h"
#include "Engine/StaticMesh.h"
#include "Engine/StaticMeshActor.h"
#include "Engine/TextureCube.h"
#include "Engine/TextureRenderTarget2D.h"
#include "Engine/World.h"
#include "HAL/IConsoleManager.h"
#include "HAL/PlatformProcess.h"
#include "Materials/MaterialInstanceDynamic.h"
#include "Modules/ModuleManager.h"
#include "RHI.h"
#include "SceneInterface.h"
#include "Serialization/JsonSerializer.h"
#include "ShaderCompiler.h"
#include "USDStageActor.h"

#include <cerrno>
#include <fcntl.h>
#include <sys/socket.h>
#include <unistd.h>

namespace
{
constexpr int32 Width = 960;
constexpr int32 Height = 540;
constexpr int32 DepthWidth = 256;
constexpr int32 DepthHeight = 144;
constexpr uint32 MaxControlBytes = 2 * 1024 * 1024;
constexpr double WeatherTileMeters = 26.0;
constexpr double WeatherHeightMeters = 8.0;

bool Transfer(int32 Socket, void* Buffer, size_t Bytes, bool bWrite)
{
    uint8* Data = static_cast<uint8*>(Buffer);
    while (Bytes)
    {
        const ssize_t Count = bWrite ? send(Socket, Data, Bytes, MSG_NOSIGNAL) : recv(Socket, Data, Bytes, 0);
        if (Count < 0 && errno == EINTR)
        {
            continue;
        }
        if (Count <= 0)
        {
            return false;
        }
        Bytes -= Count;
        Data += Count;
    }
    return true;
}

FVector CityVector(const TArray<TSharedPtr<FJsonValue>>& Value)
{
    return 100.0 * FVector(Value[0]->AsNumber(), Value[2]->AsNumber(), Value[1]->AsNumber());
}

FLinearColor JsonColor(const FJsonObject& Obj, const TCHAR* Field, const FLinearColor& Default)
{
    const TArray<TSharedPtr<FJsonValue>>* Arr = nullptr;
    if (Obj.TryGetArrayField(Field, Arr) && Arr->Num() >= 3)
    {
        return FLinearColor((*Arr)[0]->AsNumber(), (*Arr)[1]->AsNumber(), (*Arr)[2]->AsNumber());
    }
    return Default;
}

double JsonNum(const FJsonObject& Obj, const TCHAR* Field, double Default)
{
    double Out = Default;
    Obj.TryGetNumberField(Field, Out);
    return Out;
}

struct FCityActor
{
    USceneComponent* Root = nullptr;
    TArray<USceneComponent*> Walk;
    FString Mesh;
    int32 Pose = INDEX_NONE;
    int32 GestureOffset = INDEX_NONE;
};

struct FCitySignal
{
    FString Crossing;
    USceneComponent* Red = nullptr;
    USceneComponent* Green = nullptr;
    TOptional<bool> bGreen;
};
}

class FCityNavUEModule final : public IModuleInterface
{
public:
    void StartupModule() override
    {
        const FString Pipe = FPlatformMisc::GetEnvironmentVariable(TEXT("CITYNAV_UE_PIPE"));
        if (Pipe.IsNumeric())
        {
            Socket = FCString::Atoi(*Pipe);
            fcntl(Socket, F_SETFD, FD_CLOEXEC);
            Ticker = FTSTicker::GetCoreTicker().AddTicker(
                FTickerDelegate::CreateRaw(this, &FCityNavUEModule::Tick));
        }
    }

    void ShutdownModule() override
    {
        if (Ticker.IsValid())
        {
            FTSTicker::GetCoreTicker().RemoveTicker(Ticker);
        }
        if (Socket >= 0)
        {
            close(Socket);
        }
    }

private:
    bool Send(const TSharedRef<FJsonObject>& Reply, TArray<FColor>* Pixels = nullptr,
              TArray<float>* DepthMeters = nullptr) const
    {
        const int32 Bytes = Pixels ? Pixels->Num() * sizeof(FColor) : 0;
        const int32 DepthBytes = DepthMeters ? DepthMeters->Num() * sizeof(float) : 0;
        Reply->SetNumberField(TEXT("bytes"), Bytes);
        if (DepthBytes > 0)
        {
            Reply->SetNumberField(TEXT("depthBytes"), DepthBytes);
            Reply->SetNumberField(TEXT("depthWidth"), DepthWidth);
            Reply->SetNumberField(TEXT("depthHeight"), DepthHeight);
        }
        FString Message;
        FJsonSerializer::Serialize(Reply, TJsonWriterFactory<>::Create(&Message));
        FTCHARToUTF8 Text(*Message);
        uint32 Size = Text.Length();
        return Transfer(Socket, &Size, sizeof(Size), true)
            && Transfer(Socket, const_cast<ANSICHAR*>(Text.Get()), Size, true)
            && (!Bytes || Transfer(Socket, Pixels->GetData(), Bytes, true))
            && (!DepthBytes || Transfer(Socket, DepthMeters->GetData(), DepthBytes, true));
    }

    USceneComponent* Component(const FString& Path) const
    {
        USceneComponent* Result = Stage->GetGeneratedComponent(Path);
        if (Result)
        {
            Result->SetMobility(EComponentMobility::Movable);
        }
        return Result;
    }

    static void ConfigureDynamicActorTree(USceneComponent* Root)
    {
        if (!Root)
        {
            return;
        }
        TArray<USceneComponent*> All;
        All.Add(Root);
        Root->GetChildrenComponents(true, All);
        for (USceneComponent* Comp : All)
        {
            if (!Comp)
            {
                continue;
            }
            Comp->SetMobility(EComponentMobility::Movable);
            if (auto* Prim = Cast<UPrimitiveComponent>(Comp))
            {
                Prim->SetBoundsScale(4.0f);
                Prim->bUseAttachParentBound = false;
                Prim->bNeverDistanceCull = true;
                Prim->bAllowCullDistanceVolume = false;
            }
        }
    }

    bool Open(UWorld* World, const FJsonObject& Options)
    {
        Actors.Reset();
        Signals.Reset();
        if (!Stage)
        {
            Stage = World->SpawnActor<AUsdStageActor>();
            Stage->SetUsePrimKindsForCollapsing(false);
            Stage->SetKindsToCollapse(0);
            Stage->SetShareAssetsForIdenticalPrims(true);
            Stage->SetStageState(EUsdStageState::OpenedAndLoaded);
        }
        Stage->SetRootLayer(Options.GetStringField(TEXT("stage")));
        Materials.Apply(Stage, Options);
        if (!Stage->GetGeneratedComponent(TEXT("/World/City")))
        {
            return false;
        }
        int32 Index = 0;
        for (const auto& Entry : Options.GetArrayField(TEXT("instances")))
        {
            const auto& Row = *Entry->AsObject();
            const FString Path = FString::Printf(TEXT("/World/Actors/A%d"), Index++);
            FCityActor Actor;
            Actor.Mesh = Row.GetStringField(TEXT("mesh"));
            Actor.Root = Component(Path);
            if (!Actor.Root)
            {
                return false;
            }
            ConfigureDynamicActorTree(Actor.Root);
            const int32 PoseCount = static_cast<int32>(JsonNum(Row, TEXT("poseCount"),
                Actor.Mesh.StartsWith(TEXT("pedestrian:")) ? 25 : 0));
            Actor.GestureOffset = static_cast<int32>(JsonNum(Row, TEXT("gestureOffset"), INDEX_NONE));
            if (PoseCount)
            {
                for (int32 Pose = 0; Pose < PoseCount; ++Pose)
                {
                    if (USceneComponent* Part = Component(Path + FString::Printf(TEXT("/P%d"), Pose)))
                    {
                        Part->SetVisibility(false, true);
                        Actor.Walk.Add(Part);
                    }
                }
                if (Actor.Walk.Num() != PoseCount)
                {
                    return false;
                }
            }
            Actors.Add(Row.GetStringField(TEXT("id")), MoveTemp(Actor));
        }

        Index = 0;
        for (const auto& Entry : Options.GetArrayField(TEXT("posts")))
        {
            const FString Path = FString::Printf(TEXT("/World/Signals/S%d"), Index++);
            FCitySignal Signal;
            Signal.Crossing = Entry->AsObject()->GetStringField(TEXT("crossing"));
            Signal.Red = Component(Path + TEXT("Red"));
            Signal.Green = Component(Path + TEXT("Green"));
            if (!Signal.Red || !Signal.Green)
            {
                return false;
            }
            Signals.Add(MoveTemp(Signal));
        }
        Robot = Component(TEXT("/World/Robot"));
        // Disable legacy USD robot beam so our UE SpotLight controls night illumination cleanly.
        if (USceneComponent* LegacyBeam = Stage->GetGeneratedComponent(TEXT("/World/Robot/Beam")))
        {
            LegacyBeam->SetVisibility(false);
        }

        const auto& Exposure = *Options.GetObjectField(TEXT("exposure"));
        auto& Post = Capture->GetCaptureComponent2D()->PostProcessSettings;
        const bool bNight = Options.GetBoolField(TEXT("night"));
        const bool bDenseDistrict = Options.GetBoolField(TEXT("denseDistrict"));
        bool bCloudy = false;
        Options.TryGetBoolField(TEXT("overcast"), bCloudy);

        Post.CameraISO = Exposure.GetNumberField(TEXT("iso"));
        Post.CameraShutterSpeed = 1.0 / Exposure.GetNumberField(TEXT("seconds"));
        Post.DepthOfFieldFstop = Exposure.GetNumberField(TEXT("aperture"));
        Post.AutoExposureBias = bNight ? -0.26f : bDenseDistrict ? -0.50f : bCloudy ? 0.05f : -0.20f;
        Post.bOverride_ColorGammaShadows = false;
        Post.bOverride_ColorGammaMidtones = false;
        Post.bOverride_ColorGain = false;
        Post.bOverride_ColorSaturation = false;
        Post.bOverride_ColorContrast = false;
        Post.bOverride_WhiteTemp = false;
        Post.bOverride_BloomIntensity = false;
        Post.bOverride_VignetteIntensity = false;
        Post.bOverride_AmbientOcclusionIntensity = true;
        Post.AmbientOcclusionIntensity = 0.42f;
        Post.bOverride_AmbientOcclusionRadius = true;
        Post.AmbientOcclusionRadius = 55.0f;

        ConfigureSky(World, bNight, bDenseDistrict, bCloudy);
        ConfigureStreetLighting(World, Options);

        const TSharedPtr<FJsonObject>* Look = nullptr;
        if (Options.TryGetObjectField(TEXT("sceneLook"), Look))
        {
            ApplySceneLook(**Look, bDenseDistrict);
        }
        else if (bDenseDistrict && Options.TryGetObjectField(TEXT("districtLook"), Look))
        {
            ApplyDistrictLook(**Look);
        }

        if (!Fog)
        {
            Fog = World->SpawnActor<AExponentialHeightFog>(FVector(0, 0, 120), FRotator::ZeroRotator);
        }
        const TSharedPtr<FJsonObject>* Atmosphere = nullptr;
        Options.TryGetObjectField(TEXT("atmosphere"), Atmosphere);
        if (Fog)
        {
            auto* Density = Fog->GetComponent();
            if (Atmosphere)
            {
                const auto& Color = (*Atmosphere)->GetArrayField(TEXT("haze"));
                const float Visibility = (*Atmosphere)->GetNumberField(TEXT("visibility"));
                const float StartDist = static_cast<float>(JsonNum(**Atmosphere, TEXT("startDistance"), 6.0)) * 100.0f;
                const float Falloff = static_cast<float>(JsonNum(**Atmosphere, TEXT("heightFalloff"), 0.022));
                Density->SetFogDensity(0.95f / FMath::Max(3.5f, Visibility));
                Density->SetFogHeightFalloff(Falloff);
                Density->SetStartDistance(StartDist);
                Density->SetFogMaxOpacity((*Atmosphere)->GetNumberField(TEXT("scatter")));
                Density->SetFogInscatteringColor(FLinearColor(
                    FMath::Pow(Color[0]->AsNumber(), 2.2), FMath::Pow(Color[1]->AsNumber(), 2.2),
                    FMath::Pow(Color[2]->AsNumber(), 2.2)));
            }
            else if (Look && !bDenseDistrict)
            {
                // Subtle real-world urban aerial perspective even on clear days
                const float BaseFog = static_cast<float>(JsonNum(**Look, TEXT("baseFogDensity"), 0.0020));
                const float FogStart = static_cast<float>(JsonNum(**Look, TEXT("baseFogStart"), 28.0)) * 100.0f;
                const FLinearColor FogCol = JsonColor(**Look, TEXT("horizonColor"), FLinearColor(0.55f, 0.68f, 0.85f));
                Density->SetFogDensity(BaseFog);
                Density->SetFogHeightFalloff(0.018f);
                Density->SetStartDistance(FogStart);
                Density->SetFogMaxOpacity(0.45f);
                Density->SetFogInscatteringColor(FogCol);
            }
            else
            {
                Density->SetFogDensity(0.0f);
            }
        }
        ConfigureWeather(World, Options, Atmosphere ? Atmosphere->Get() : nullptr);
        return true;
    }

    void ApplySceneLook(const FJsonObject& Look, bool bDenseDistrict)
    {
        auto& Post = Capture->GetCaptureComponent2D()->PostProcessSettings;
        Post.AutoExposureBias = JsonNum(Look, TEXT("exposure"), -0.15);

        // ACES filmic tone curve for rich highlight rolloff & clean shadow readability
        Post.bOverride_FilmSlope = true;
        Post.FilmSlope = JsonNum(Look, TEXT("filmSlope"), 0.86);
        Post.bOverride_FilmToe = true;
        Post.FilmToe = JsonNum(Look, TEXT("filmToe"), 0.48);
        Post.bOverride_FilmShoulder = true;
        Post.FilmShoulder = JsonNum(Look, TEXT("filmShoulder"), 0.24);

        Post.bOverride_WhiteTemp = true;
        Post.WhiteTemp = JsonNum(Look, TEXT("whiteTemp"), 6500.0);
        Post.bOverride_ColorSaturation = true;
        const float Sat = JsonNum(Look, TEXT("saturation"), 1.0);
        Post.ColorSaturation = FVector4(Sat, Sat, Sat, 1.0);
        Post.bOverride_ColorContrast = true;
        const float Con = JsonNum(Look, TEXT("contrast"), 1.0);
        Post.ColorContrast = FVector4(Con, Con, Con, 1.0);

        Post.bOverride_ColorGammaShadows = true;
        Post.ColorGammaShadows = FVector4(1, 1, 1, JsonNum(Look, TEXT("shadowGamma"), 1.03));
        Post.bOverride_ColorGammaMidtones = true;
        Post.ColorGammaMidtones = FVector4(1, 1, 1, JsonNum(Look, TEXT("midtoneGamma"), 1.0));
        const FLinearColor Gain = JsonColor(Look, TEXT("gain"), FLinearColor::White);
        Post.bOverride_ColorGain = true;
        Post.ColorGain = FVector4(Gain.R, Gain.G, Gain.B, 1.0);

        Post.bOverride_BloomIntensity = true;
        Post.BloomIntensity = JsonNum(Look, TEXT("bloom"), 0.22);
        Post.bOverride_BloomThreshold = true;
        Post.BloomThreshold = JsonNum(Look, TEXT("bloomThreshold"), 1.15);
        Post.bOverride_VignetteIntensity = true;
        Post.VignetteIntensity = JsonNum(Look, TEXT("vignette"), 0.16);

        // Controlled Sun / Moon Directional Light for synthetic scenes
        if (!bDenseDistrict && MainSun)
        {
            if (auto* ImportedSun = Cast<UDirectionalLightComponent>(Stage->GetGeneratedComponent(TEXT("/World/Lights/Sun"))))
            {
                ImportedSun->SetVisibility(false);
            }
            const float SunLux = JsonNum(Look, TEXT("sunLux"), 0.0);
            const float SunPitch = JsonNum(Look, TEXT("sunPitch"), -42.0);
            const float SunYaw = JsonNum(Look, TEXT("sunYaw"), -35.0);
            const float SunAngle = JsonNum(Look, TEXT("sunAngle"), 1.2);
            const FLinearColor SunColor = JsonColor(Look, TEXT("sunColor"), FLinearColor(1.0f, 0.94f, 0.84f));
            MainSun->SetActorRotation(FRotator(SunPitch, SunYaw, 0.0f));
            auto* SunComp = CastChecked<UDirectionalLightComponent>(MainSun->GetLightComponent());
            SunComp->SetVisibility(SunLux > 0.01f);
            SunComp->SetIntensity(SunLux);
            SunComp->SetLightColor(SunColor);
            SunComp->SetLightSourceAngle(SunAngle);
            // Near the curb, the default long-distance cascade bias visibly
            // detaches tyres and feet from their shadows.
            SunComp->SetDynamicShadowDistanceMovableLight(9200.f);
            SunComp->SetDynamicShadowCascades(3);
            SunComp->SetShadowBias(.16f);
            SunComp->SetShadowSlopeBias(.28f);
            SunComp->SetCastShadows(SunLux > 0.5f);
            SunComp->SetAtmosphereSunLight(SunLux > 0.01f);
        }

        // Hemisphere Sky Bounce Fill lights (keeps shadow sides natural, never pitch black!)
        const FLinearColor FillCol = JsonColor(Look, TEXT("fillColor"), FLinearColor(0.84f, 0.92f, 1.0f));
        auto* FillComp = CastChecked<UDirectionalLightComponent>(Fill->GetLightComponent());
        FillComp->SetLightColor(FillCol);
        FillComp->SetIntensity(JsonNum(Look, TEXT("fillLux"), 120.0));
        FillComp->SetAtmosphereSunLight(false);

        const float SideLux = JsonNum(Look, TEXT("sideLux"), 45.0);
        const float SidePitch = JsonNum(Look, TEXT("sidePitch"), -42.0);
        const float FirstSideScale = JsonNum(Look, TEXT("firstSideScale"), 1.0);
        const float SideYawOffset = JsonNum(Look, TEXT("sideYawOffset"), 0.0);
        const FLinearColor SideCol = JsonColor(Look, TEXT("sideColor"), FillCol);
        for (int32 Index = 0; Index < SkyFill.Num(); ++Index)
        {
            auto* Support = SkyFill[Index];
            Support->SetActorRotation(FRotator(SidePitch, 181.0f + 120.0f * Index + SideYawOffset, 0.0f));
            auto* Comp = CastChecked<UDirectionalLightComponent>(Support->GetLightComponent());
            Comp->SetLightColor(SideCol);
            Comp->SetIntensity(SideLux * (Index == 0 ? FirstSideScale : 1.0f));
        }

        // SkyLight IBL intensity & tint
        auto* Skylight = Ambient->GetLightComponent();
        Skylight->SetIntensity(JsonNum(Look, TEXT("skyIntensity"), 1.4));
        Skylight->SetLightColor(JsonColor(Look, TEXT("skyLightTint"), FLinearColor::White));
        Skylight->RecaptureSky();

        // Photographic HDRI SkyDome parameters
        if (SkyDomeMaterial)
        {
            SkyDomeMaterial->SetScalarParameterValue(TEXT("SkyExposure"), JsonNum(Look, TEXT("skyDomeExposure"), 1.0));
            SkyDomeMaterial->SetScalarParameterValue(TEXT("SkyYaw"), JsonNum(Look, TEXT("skyYaw"), 0.0));
            SkyDomeMaterial->SetVectorParameterValue(TEXT("SkyTint"), JsonColor(Look, TEXT("skyDomeTint"), FLinearColor::White));
            SkyDomeMaterial->SetVectorParameterValue(TEXT("HorizonColor"), JsonColor(Look, TEXT("horizonColor"), FLinearColor(0.65f, 0.75f, 0.88f)));
            SkyDomeMaterial->SetScalarParameterValue(TEXT("HorizonMix"), JsonNum(Look, TEXT("horizonMix"), 0.25));
        }

        // Practical streetlamps
        const float PracticalLumens = JsonNum(Look, TEXT("practicalLumens"), 0.0);
        const FLinearColor LampColor = JsonColor(Look, TEXT("lampColor"), FLinearColor(1.0f, 0.67f, 0.34f));
        StreetShadowCount = FMath::Clamp(static_cast<int32>(JsonNum(Look, TEXT("shadowedStreetLights"), 0.0)), 0, 3);
        for (auto* Lamp : PracticalLights)
        {
            auto* Comp = Lamp->PointLightComponent.Get();
            Comp->SetIntensity(PracticalLumens);
            Comp->SetLightColor(LampColor);
        }
        const float LegacyScale = JsonNum(Look, TEXT("legacyLampScale"), 0.0);
        for (const auto& Lamp : LegacyLights)
        {
            Lamp.Key->SetIntensity(Lamp.Value * LegacyScale);
        }

        // Robot headlight
        if (Headlight)
        {
            const float BeamLumens = JsonNum(Look, TEXT("headlightLumens"), 0.0);
            auto* Spot = Headlight->SpotLightComponent.Get();
            Spot->SetIntensity(BeamLumens);
            Spot->SetVisibility(BeamLumens > 1.0f);
        }
    }

    void ApplyDistrictLook(const FJsonObject& Look)
    {
        auto& Post = Capture->GetCaptureComponent2D()->PostProcessSettings;
        Post.AutoExposureBias = Look.GetNumberField(TEXT("exposure"));
        Post.bOverride_ColorGammaShadows = true;
        Post.ColorGammaShadows = FVector4(1, 1, 1, Look.GetNumberField(TEXT("shadowGamma")));
        Post.bOverride_ColorGammaMidtones = true;
        Post.ColorGammaMidtones = FVector4(1, 1, 1, Look.GetNumberField(TEXT("midtoneGamma")));
        const auto& Gain = Look.GetArrayField(TEXT("gain"));
        Post.bOverride_ColorGain = true;
        Post.ColorGain = FVector4(Gain[0]->AsNumber(), Gain[1]->AsNumber(), Gain[2]->AsNumber(), 1);
        Fill->GetLightComponent()->SetIntensity(Look.GetNumberField(TEXT("fillLux")));
        double FirstSideScale = 1.0;
        double SideYawOffset = 0.0;
        Look.TryGetNumberField(TEXT("firstSideScale"), FirstSideScale);
        Look.TryGetNumberField(TEXT("sideYawOffset"), SideYawOffset);
        for (int32 Index = 0; Index < SkyFill.Num(); ++Index)
        {
            auto* Support = SkyFill[Index];
            Support->SetActorRotation(FRotator(Look.GetNumberField(TEXT("sidePitch")),
                181.0 + 120.0 * Index + SideYawOffset, 0));
            Support->GetLightComponent()->SetIntensity(
                Look.GetNumberField(TEXT("sideLux")) * (Index == 0 ? FirstSideScale : 1.0));
        }
        Ambient->GetLightComponent()->SetIntensity(Look.GetNumberField(TEXT("skyIntensity")));
        double PracticalLumens = 0.0;
        Look.TryGetNumberField(TEXT("practicalLumens"), PracticalLumens);
        double ShadowCount = 0.0;
        Look.TryGetNumberField(TEXT("shadowedStreetLights"), ShadowCount);
        StreetShadowCount = FMath::Clamp(static_cast<int32>(ShadowCount), 0, 3);
        for (auto* Lamp : PracticalLights)
        {
            Lamp->PointLightComponent->SetIntensity(PracticalLumens);
        }
        double LegacyScale = 1.0;
        Look.TryGetNumberField(TEXT("legacyLampScale"), LegacyScale);
        for (const auto& Lamp : LegacyLights)
        {
            Lamp.Key->SetIntensity(Lamp.Value * LegacyScale);
        }
    }

    void ConfigureStreetLighting(UWorld* World, const FJsonObject& Options)
    {
        for (auto* Lamp : PracticalLights)
        {
            Lamp->Destroy();
        }
        PracticalLights.Reset();
        LegacyLights.Reset();
        StreetShadowCount = 0;

        for (int32 Index = 0; ; ++Index)
        {
            auto* Light = Cast<UPointLightComponent>(Stage->GetGeneratedComponent(
                FString::Printf(TEXT("/World/Lights/Street%d"), Index)));
            if (!Light)
            {
                break;
            }
            LegacyLights.Emplace(Light, Light->Intensity);
        }

        const TArray<TSharedPtr<FJsonValue>>* Fixtures = nullptr;
        if (!Options.TryGetArrayField(TEXT("streetFixtures"), Fixtures))
        {
            return;
        }
        for (const auto& Fixture : *Fixtures)
        {
            const auto& Data = *Fixture->AsObject();
            auto* Lamp = World->SpawnActor<APointLight>(CityVector(Data.GetArrayField(TEXT("position"))),
                FRotator::ZeroRotator);
            auto* Light = Lamp->PointLightComponent.Get();
            Light->SetMobility(EComponentMobility::Movable);
            Light->SetIntensityUnits(ELightUnits::Lumens);
            Light->SetIntensity(0);
            Light->SetCastShadows(false);
            Light->SetLightColor(FLinearColor(1.0f, 0.66f, 0.34f));
            Light->SetAttenuationRadius(100.0f * Data.GetNumberField(TEXT("range")));
            Light->SetSourceRadius(16.0f);
            Light->MaxDrawDistance = 7500.0f;
            Light->MaxDistanceFadeRange = 1500.0f;
            PracticalLights.Add(Lamp);
        }
    }

    void UpdateStreetShadows(const FVector& Eye)
    {
        TArray<int32, TInlineAllocator<40>> Nearest;
        if (StreetShadowCount)
        {
            for (int32 Index = 0; Index < PracticalLights.Num(); ++Index)
            {
                const auto* Lamp = PracticalLights[Index];
                if (FVector::DistSquared(Eye, Lamp->GetActorLocation()) < FMath::Square(1800.f))
                {
                    Nearest.Add(Index);
                }
            }
            Nearest.Sort([this, &Eye](int32 A, int32 B)
            {
                auto Distance = [this, &Eye](int32 Index)
                {
                    const auto* Lamp = PracticalLights[Index];
                    return FVector::DistSquared(Eye, Lamp->GetActorLocation())
                        * (Lamp->PointLightComponent->CastShadows ? 0.85 : 1.0);
                };
                return Distance(A) < Distance(B);
            });
        }
        for (int32 Index = 0; Index < PracticalLights.Num(); ++Index)
        {
            const int32 Rank = Nearest.Find(Index);
            const bool bShadow = Rank != INDEX_NONE && Rank < StreetShadowCount;
            auto* Light = PracticalLights[Index]->PointLightComponent.Get();
            if (Light->CastShadows != bShadow)
            {
                Light->SetCastShadows(bShadow);
            }
        }
    }

    void ConfigureSky(UWorld* World, bool bNight, bool bDenseDistrict, bool bCloudy)
    {
        if (!Sky)
        {
            Sky = World->SpawnActor<ASkyAtmosphere>();
            MainSun = World->SpawnActor<ADirectionalLight>(FVector::ZeroVector, FRotator(-42, -35, 0));
            auto* SunComp = CastChecked<UDirectionalLightComponent>(MainSun->GetLightComponent());
            SunComp->SetMobility(EComponentMobility::Movable);
            SunComp->SetIntensity(0.0f);
            SunComp->SetVisibility(false);

            Fill = World->SpawnActor<ADirectionalLight>(FVector::ZeroVector, FRotator(-37, 61, 0));
            for (const float Azimuth : {181.0f, 301.0f})
            {
                SkyFill.Add(World->SpawnActor<ADirectionalLight>(FVector::ZeroVector, FRotator(-47, Azimuth, 0)));
            }
            Ambient = World->SpawnActor<ASkyLight>();
            Ambient->GetLightComponent()->SetMobility(EComponentMobility::Movable);

            Headlight = World->SpawnActor<ASpotLight>();
            auto* Spot = Headlight->SpotLightComponent.Get();
            Spot->SetMobility(EComponentMobility::Movable);
            Spot->SetIntensityUnits(ELightUnits::Lumens);
            Spot->SetIntensity(0.0f);
            Spot->SetCastShadows(false);
            Spot->SetLightColor(FLinearColor(0.92f, 0.95f, 1.0f));
            Spot->SetInnerConeAngle(20.0f);
            Spot->SetOuterConeAngle(46.0f);
            Spot->SetAttenuationRadius(2600.0f);
            Spot->SetSourceRadius(6.0f);
            Spot->SetVisibility(false);

            SkyDome = World->SpawnActor<AStaticMeshActor>();
            auto* DomeMesh = SkyDome->GetStaticMeshComponent();
            DomeMesh->SetMobility(EComponentMobility::Movable);
            DomeMesh->SetStaticMesh(LoadObject<UStaticMesh>(nullptr, TEXT("/Engine/BasicShapes/Sphere.Sphere")));
            DomeMesh->SetCollisionEnabled(ECollisionEnabled::NoCollision);
            DomeMesh->SetCastShadow(false);
            DomeMesh->bVisibleInRayTracing = false;
            DomeMesh->bAllowCullDistanceVolume = false;
            DomeMesh->SetBoundsScale(100.0f);
            DomeMesh->SetWorldScale3D(FVector(295.0f));
        }
        if (bDenseDistrict && MainSun)
        {
            MainSun->GetLightComponent()->SetVisibility(false);
        }
        const bool bSoftDay = bCloudy && !bNight && !bDenseDistrict;
        const auto* Air = GetDefault<USkyAtmosphereComponent>();
        Sky->GetComponent()->SetRayleighScattering(bSoftDay ? FLinearColor::White : Air->RayleighScattering);
        Sky->GetComponent()->SetRayleighScatteringScale(Air->RayleighScatteringScale * (bSoftDay ? 0.65f : 1.0f));
        Sky->GetComponent()->SetMieScatteringScale(Air->MieScatteringScale * (bSoftDay ? 4.0f : 1.0f));

        UTextureCube* SkyMap = nullptr;
        if (auto* Imported = Cast<USkyLightComponent>(Stage->GetGeneratedComponent(TEXT("/World/Lights/Sky"))))
        {
            SkyMap = Imported->Cubemap.Get();
            Imported->SetVisibility(false);
        }
        if (auto* Horizon = Cast<USkyLightComponent>(Stage->GetGeneratedComponent(TEXT("/World/Lights/Horizon"))))
        {
            Horizon->SetVisibility(false);
        }
        if (SkyDome)
        {
            auto* DomeMesh = SkyDome->GetStaticMeshComponent();
            if (SkyMap && !bDenseDistrict)
            {
                SkyDomeMaterial = Materials.CreateSkyDome(SkyDome, SkyMap);
                DomeMesh->SetMaterial(0, SkyDomeMaterial);
                DomeMesh->SetVisibility(true);
            }
            else
            {
                SkyDomeMaterial = nullptr;
                DomeMesh->SetVisibility(false);
            }
        }
        auto* Sun = Cast<UDirectionalLightComponent>(Stage->GetGeneratedComponent(TEXT("/World/Lights/Sun")));
        if (Sun && bDenseDistrict)
        {
            Sun->SetAtmosphereSunLight(true);
        }
        if (auto* Light = Cast<UDirectionalLightComponent>(Fill->GetLightComponent()))
        {
            Light->SetAtmosphereSunLight(bDenseDistrict && !Sun);
            Light->SetCastShadows(false);
            const FLinearColor DayColor = bDenseDistrict ? FLinearColor(0.94f, 0.97f, 1.0f) : FLinearColor(0.90f, 0.95f, 1.0f);
            Light->SetLightColor(bNight ? FLinearColor(0.55f, 0.70f, 1.0f) : DayColor);
            Light->SetIntensity(bNight ? 3.0f : bDenseDistrict ? 220.0f : bSoftDay ? 420.0f : 120.0f);
            Light->SetSpecularScale(0.0f);
        }
        for (int32 Index = 0; Index < SkyFill.Num(); ++Index)
        {
            auto* Support = SkyFill[Index];
            Support->SetActorRotation(FRotator(-47, 181 + 120 * Index, 0));
            auto* Light = CastChecked<UDirectionalLightComponent>(Support->GetLightComponent());
            Light->SetAtmosphereSunLight(false);
            Light->SetCastShadows(false);
            Light->SetLightColor(FLinearColor(0.88f, 0.95f, 1.0f));
            Light->SetIntensity(bNight ? 0.0f : bDenseDistrict ? 105.0f : bSoftDay ? 220.0f : 40.0f);
            Light->SetSpecularScale(0.0f);
        }
        auto* Skylight = Ambient->GetLightComponent();
        Skylight->SourceType = SkyMap ? SLS_SpecifiedCubemap : SLS_CapturedScene;
        Skylight->SetCubemap(SkyMap);
        Skylight->SetIntensity(bNight ? 0.25f : bDenseDistrict ? 0.65f : bSoftDay ? 2.1f : 1.4f);
        Skylight->RecaptureSky();
    }

    void ConfigureWeather(UWorld* World, const FJsonObject& Options, const FJsonObject* Atmosphere)
    {
        WeatherMaterial = nullptr;
        if (Precipitation)
        {
            Precipitation->ClearInstances();
        }
        if (!Atmosphere || Atmosphere->GetNumberField(TEXT("rain")) <= 0)
        {
            return;
        }
        if (!Precipitation)
        {
            AActor* Owner = World->SpawnActor<AActor>();
            Precipitation = NewObject<UInstancedStaticMeshComponent>(Owner);
            Owner->SetRootComponent(Precipitation);
            Precipitation->SetMobility(EComponentMobility::Movable);
            Precipitation->SetCollisionEnabled(ECollisionEnabled::NoCollision);
            Precipitation->SetCanEverAffectNavigation(false);
            Precipitation->SetGenerateOverlapEvents(false);
            Precipitation->ClearFlags(RF_Transactional);
            Precipitation->SetCastShadow(false);
            Precipitation->bVisibleInRayTracing = false;
            Precipitation->RegisterComponent();
            Precipitation->SetBoundsScale(1.15f);
        }
        bSnow = Atmosphere->GetBoolField(TEXT("snow"));
        Wind = Atmosphere->GetNumberField(TEXT("wind"));
        const bool bNight = Options.GetBoolField(TEXT("night"));
        const TCHAR* Shape = bSnow ? TEXT("/Engine/BasicShapes/Sphere.Sphere") : TEXT("/Engine/BasicShapes/Cube.Cube");
        Precipitation->SetStaticMesh(LoadObject<UStaticMesh>(nullptr, Shape));
        Precipitation->SetNumCustomDataFloats(3);
        const float RainGlow = bSnow ? (bNight ? 0.45f : 0.35f) : (bNight ? 0.65f : 0.30f);
        WeatherMaterial = Materials.CreateWeather(Precipitation, bSnow, Wind,
            FVector(WeatherTileMeters, WeatherTileMeters, WeatherHeightMeters), RainGlow);
        Precipitation->SetMaterial(0, WeatherMaterial);
        const int32 Count = FMath::Clamp(FMath::RoundToInt32(Atmosphere->GetNumberField(TEXT("rain")) * 340), 0, 1100);
        const uint32 Seed = static_cast<uint32>(Options.GetNumberField(TEXT("seed")));
        FRandomStream Random(static_cast<int32>(Seed));
        for (int32 Index = 0; Index < Count; ++Index)
        {
            const FVector Drop(Random.FRand() * WeatherTileMeters, Random.FRand() * WeatherTileMeters,
                               Random.FRand() * WeatherHeightMeters);
            const FVector Position = 100 * (Drop - FVector(WeatherTileMeters / 2, WeatherTileMeters / 2, 0));
            const float SizeVar = 0.75f + Random.FRand() * 0.65f;
            const FVector Scale = bSnow ? FVector(0.024f * SizeVar) : FVector(0.0048f, 0.0048f, 0.17f * SizeVar);
            const FRotator Rotation(0, 0, bSnow ? 0 : 34 * Wind);
            Precipitation->AddInstance(FTransform(Rotation, Position, Scale));
            Precipitation->SetCustomDataValue(Index, 0, Drop.X);
            Precipitation->SetCustomDataValue(Index, 1, Drop.Y);
            Precipitation->SetCustomDataValue(Index, 2, Drop.Z);
        }
        Precipitation->MarkRenderStateDirty();
        WeatherTime = 0;
        WeatherEye = FVector::ZeroVector;
    }

    void UpdateWeather(const FVector& Eye, double Seconds)
    {
        if (!WeatherMaterial)
        {
            return;
        }
        const FVector CameraMeters = Eye / 100;
        WeatherMaterial->SetScalarParameterValue(TEXT("PreviousWeatherTime"), WeatherTime);
        WeatherMaterial->SetVectorParameterValue(TEXT("PreviousWeatherEye"), FLinearColor(WeatherEye.X, WeatherEye.Y, 0));
        WeatherMaterial->SetScalarParameterValue(TEXT("WeatherTime"), Seconds);
        WeatherMaterial->SetVectorParameterValue(TEXT("WeatherEye"), FLinearColor(CameraMeters.X, CameraMeters.Y, 0));
        Precipitation->SetWorldLocation(FVector(Eye.X, Eye.Y, 0));
        WeatherTime = Seconds;
        WeatherEye = CameraMeters;
    }

    bool Update(const FJsonObject& State)
    {
        const auto& Camera = *State.GetObjectField(TEXT("camera"));
        const FVector Eye = CityVector(Camera.GetArrayField(TEXT("eye")));
        const FVector Target = CityVector(Camera.GetArrayField(TEXT("target")));
        const FRotator Rotation = (Target - Eye).Rotation();
        const FString Stream = State.GetStringField(TEXT("stream"));
        const double Tick = State.GetNumberField(TEXT("tick"));
        auto* Sensor = Capture->GetCaptureComponent2D();
        Sensor->bCameraCutThisFrame = Stream != PreviousStream || Tick < PreviousTick;
        PreviousStream = Stream;
        PreviousTick = Tick;
        Capture->SetActorLocationAndRotation(Eye, Rotation);
        Sensor->FOVAngle = Camera.GetNumberField(TEXT("fov"));
        Sensor->MaxViewDistanceOverride = Camera.GetNumberField(TEXT("far")) * 100;
        if (DepthCapture)
        {
            auto* DepthCam = DepthCapture->GetCaptureComponent2D();
            DepthCam->bCameraCutThisFrame = Sensor->bCameraCutThisFrame;
            DepthCapture->SetActorLocationAndRotation(Eye, Rotation);
            DepthCam->FOVAngle = Sensor->FOVAngle;
            DepthCam->MaxViewDistanceOverride = Sensor->MaxViewDistanceOverride;
        }
        if (SkyDome)
        {
            SkyDome->SetActorLocation(Eye);
            SkyDome->GetStaticMeshComponent()->MarkRenderTransformDirty();
        }
        if (Headlight)
        {
            Headlight->SetActorLocationAndRotation(Eye + Rotation.Vector() * 12.0f + FVector(0, 0, -10.0f), Rotation);
        }
        IStreamingManager::Get().AddViewInformation(Eye, Width,
            Width / FMath::Tan(FMath::DegreesToRadians(Sensor->FOVAngle * 0.5f)), 1.f, true, 1.f);
        Materials.UpdateStreaming();
        double RenderTime = Tick * 0.05;
        State.TryGetNumberField(TEXT("renderTime"), RenderTime);
        Materials.UpdateTime(RenderTime);
        UpdateWeather(Eye, RenderTime);
        UpdateStreetShadows(Eye);
        if (Robot)
        {
            Robot->SetWorldLocationAndRotation(Eye, Rotation);
        }
        TSet<FString> Updated;
        for (const auto& Entry : State.GetArrayField(TEXT("actors")))
        {
            const auto& Row = *Entry->AsObject();
            const FString Id = Row.GetStringField(TEXT("id"));
            auto* Actor = Actors.Find(Id);
            if (!Actor || Actor->Mesh != Row.GetStringField(TEXT("mesh")))
            {
                return false;
            }
            const FVector Position = 100.0 * FVector(Row.GetNumberField(TEXT("x")),
                Row.GetNumberField(TEXT("z")), Row.GetNumberField(TEXT("y")));
            const FRotator Facing(0, FMath::RadiansToDegrees(Row.GetNumberField(TEXT("yaw"))), 0);
            Actor->Root->SetVisibility(true, false);
            Actor->Root->SetWorldLocationAndRotation(Position, Facing);
            if (Actor->Walk.Num())
            {
                double Phase = 0;
                int32 Pose = 0;
                if (Actor->GestureOffset != INDEX_NONE)
                {
                    const double Rate = 5.5 + (Actor->GestureOffset % 4) * .65;
                    Pose = (FMath::FloorToInt(RenderTime * Rate) + Actor->GestureOffset) % Actor->Walk.Num();
                }
                else if (Actor->Mesh.StartsWith(TEXT("bike:")))
                {
                    Row.TryGetNumberField(TEXT("cyclePhase"), Phase);
                    Pose = FMath::Clamp(static_cast<int32>(Phase * Actor->Walk.Num()), 0, Actor->Walk.Num()-1);
                }
                else
                {
                    const int32 LegacyPose = Row.GetIntegerField(TEXT("walkPose"));
                    Pose = Row.TryGetNumberField(TEXT("walkPhase"), Phase)
                        ? 1 + FMath::Clamp(static_cast<int32>(Phase * 24), 0, 23)
                        : LegacyPose == 0 ? 0 : 1 + (LegacyPose - 1) * 3;
                }
                if (!Actor->Walk.IsValidIndex(Pose))
                {
                    return false;
                }
                if (Actor->Pose != Pose)
                {
                    if (Actor->Walk.IsValidIndex(Actor->Pose))
                    {
                        Actor->Walk[Actor->Pose]->SetVisibility(false, true);
                    }
                    Actor->Walk[Pose]->SetVisibility(true, true);
                    Actor->Walk[Pose]->UpdateComponentToWorld();
                    Actor->Walk[Pose]->MarkRenderStateDirty();
                    Actor->Pose = Pose;
                }
            }
            Updated.Add(Id);
        }
        for (const auto& Entry : Actors)
        {
            if (!Updated.Contains(Entry.Key))
            {
                Entry.Value.Root->SetWorldLocation(FVector(0, 0, -10000));
            }
        }
        const auto& Lights = *State.GetObjectField(TEXT("signals"));
        for (auto& Signal : Signals)
        {
            bool bGreen = false;
            if (!Lights.TryGetBoolField(Signal.Crossing, bGreen))
            {
                return false;
            }
            if (!Signal.bGreen.IsSet() || Signal.bGreen.GetValue() != bGreen)
            {
                Signal.Red->SetVisibility(!bGreen, true);
                Signal.Green->SetVisibility(bGreen, true);
                Signal.bGreen = bGreen;
            }
        }
        return true;
    }

    void CreateCamera(UWorld* World)
    {
        GetMutableDefault<UEditorPerformanceSettings>()->bThrottleCPUWhenNotForeground = false;
        for (auto* Viewport : GEditor->GetAllViewportClients())
        {
            Viewport->SetRealtime(false);
        }
        IConsoleManager::Get().FindConsoleVariable(TEXT("t.MaxFPS"))->Set(120, ECVF_SetByCode);
        if (auto* CVar = IConsoleManager::Get().FindConsoleVariable(TEXT("r.AllowOcclusionQueries")))
        {
            CVar->Set(0, ECVF_SetByCode);
        }
        if (auto* CVar = IConsoleManager::Get().FindConsoleVariable(TEXT("r.HZBOcclusion")))
        {
            CVar->Set(0, ECVF_SetByCode);
        }
        if (auto* CVar = IConsoleManager::Get().FindConsoleVariable(TEXT("r.TemporalAACurrentFrameWeight")))
        {
            CVar->Set(0.45f, ECVF_SetByCode);
        }
        GEditor->SmoothedFrameRateRange = FFloatRange::All();
        Capture = World->SpawnActor<ASceneCapture2D>();
        auto* Camera = Capture->GetCaptureComponent2D();
        Camera->bCaptureEveryFrame = false;
        Camera->bCaptureOnMovement = false;
        Camera->bAlwaysPersistRenderingState = true;
        Camera->CaptureSource = SCS_FinalColorLDR;
        Camera->PostProcessBlendWeight = 1;
        Camera->ShowFlags.SetEyeAdaptation(true);
        Camera->ShowFlags.SetAtmosphere(true);
        Camera->ShowFlags.SetTemporalAA(true);
        Camera->ShowFlags.SetDepthOfField(false);
        Camera->bOverride_CustomNearClippingPlane = true;
        Camera->CustomNearClippingPlane = 5.5f;
        Camera->TextureTarget = NewObject<UTextureRenderTarget2D>(Capture);
        Camera->TextureTarget->TargetGamma = 2.2f;
        Camera->TextureTarget->InitCustomFormat(Width, Height, PF_B8G8R8A8, false);
        Camera->TextureTarget->UpdateResourceImmediate();
        auto& Post = Camera->PostProcessSettings;
        Post.bOverride_DynamicGlobalIlluminationMethod = true;
        Post.DynamicGlobalIlluminationMethod = EDynamicGlobalIlluminationMethod::Lumen;
        Post.bOverride_ReflectionMethod = true;
        Post.ReflectionMethod = EReflectionMethod::Lumen;
        Post.bOverride_AutoExposureMethod = true;
        Post.AutoExposureMethod = AEM_Manual;
        Post.bOverride_AutoExposureApplyPhysicalCameraExposure = true;
        Post.AutoExposureApplyPhysicalCameraExposure = true;
        Post.bOverride_AutoExposureBias = true;
        Post.bOverride_CameraShutterSpeed = true;
        Post.bOverride_CameraISO = true;
        Post.bOverride_DepthOfFieldFstop = true;
        Post.bOverride_MotionBlurAmount = true;
        Post.MotionBlurAmount = 0.0f;

        DepthCapture = World->SpawnActor<ASceneCapture2D>();
        auto* DepthCam = DepthCapture->GetCaptureComponent2D();
        DepthCam->bCaptureEveryFrame = false;
        DepthCam->bCaptureOnMovement = false;
        DepthCam->bAlwaysPersistRenderingState = false;
        DepthCam->CaptureSource = SCS_SceneDepth;
        DepthCam->PostProcessBlendWeight = 0.0f;
        DepthCam->ShowFlags.SetAtmosphere(false);
        DepthCam->ShowFlags.SetFog(false);
        DepthCam->ShowFlags.SetEyeAdaptation(false);
        DepthCam->ShowFlags.SetTemporalAA(false);
        DepthCam->ShowFlags.SetMotionBlur(false);
        DepthCam->ShowFlags.SetBloom(false);
        DepthCam->ShowFlags.SetDepthOfField(false);
        DepthCam->ShowFlags.SetDynamicShadows(false);
        DepthCam->bOverride_CustomNearClippingPlane = true;
        DepthCam->CustomNearClippingPlane = 5.5f;
        DepthCam->TextureTarget = NewObject<UTextureRenderTarget2D>(DepthCapture);
        DepthCam->TextureTarget->InitCustomFormat(DepthWidth, DepthHeight, PF_FloatRGBA, true);
        DepthCam->TextureTarget->UpdateResourceImmediate();
    }

    bool Tick(float)
    {
        UWorld* World = GEditor ? GEditor->GetEditorWorldContext().World() : nullptr;
        if (!World)
        {
            return true;
        }
        if (!bReady)
        {
            CreateCamera(World);
            auto Reply = MakeShared<FJsonObject>();
            Reply->SetBoolField(TEXT("ready"), true);
            bReady = Send(Reply);
            if (!bReady)
            {
                return false;
            }
        }
        uint32 Size = 0;
        const ssize_t Available = recv(Socket, &Size, sizeof(Size), MSG_DONTWAIT | MSG_PEEK);
        if (Available < 0 && (errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR))
        {
            if (bFastTicks && FPlatformTime::Seconds() - LastCaptureTime > 0.2)
            {
                IConsoleManager::Get().FindConsoleVariable(TEXT("t.MaxFPS"))->Set(120, ECVF_SetByCode);
                bFastTicks = false;
            }
            return true;
        }
        if (Available == 0 || Available < 0 || Size > MaxControlBytes)
        {
            FPlatformMisc::RequestExit(false);
            return false;
        }
        if (Available != sizeof(Size))
        {
            return true;
        }
        if (!bFastTicks)
        {
            IConsoleManager::Get().FindConsoleVariable(TEXT("t.MaxFPS"))->Set(240, ECVF_SetByCode);
            bFastTicks = true;
        }
        Transfer(Socket, &Size, sizeof(Size), false);
        TArray<ANSICHAR> Text;
        Text.SetNumUninitialized(Size + 1);
        if (!Transfer(Socket, Text.GetData(), Size, false))
        {
            return false;
        }
        Text[Size] = 0;
        TSharedPtr<FJsonObject> Job;
        if (!FJsonSerializer::Deserialize(TJsonReaderFactory<>::Create(UTF8_TO_TCHAR(Text.GetData())), Job) || !Job)
        {
            return false;
        }
        auto Reply = MakeShared<FJsonObject>();
        TArray<FColor> Pixels;
        TArray<float> DepthMeters;
        const double Start = FPlatformTime::Seconds();
        const TSharedPtr<FJsonObject>* Scene = nullptr;
        const bool bSceneChanged = Job->TryGetObjectField(TEXT("open"), Scene);
        const auto StateObj = Job->GetObjectField(TEXT("state"));
        bool bWantDepth = false;
        if (StateObj)
        {
            StateObj->TryGetBoolField(TEXT("nativeSensors"), bWantDepth);
        }
        if (bSceneChanged && !Open(World, **Scene))
        {
            Reply->SetStringField(TEXT("error"), TEXT("Unreal USD importer did not bind all CityNav prims"));
        }
        else if (!Update(*StateObj))
        {
            Reply->SetBoolField(TEXT("invalid"), true);
        }
        else
        {
            const TSharedPtr<FJsonObject>* Calibration = nullptr;
            if (Job->TryGetObjectField(TEXT("calibration"), Calibration))
            {
                ApplyDistrictLook(**Calibration);
            }
            const double Updated = FPlatformTime::Seconds();
            auto* Camera = Capture->GetCaptureComponent2D();
            if (bSceneChanged)
            {
                Camera->bCameraCutThisFrame = true;
                FAssetCompilingManager::Get().FinishAllCompilation();
                if (GShaderCompilingManager)
                {
                    GShaderCompilingManager->FinishAllCompilation();
                }
                if (SkyDome)
                {
                    SkyDome->GetStaticMeshComponent()->MarkRenderStateDirty();
                }
                IStreamingManager::Get().StreamAllResources(1.f);
                Materials.WarmStreaming();
            }
            FReadSurfaceDataFlags Flags(RCM_UNorm);
            Flags.SetLinearToGamma(false);
            bool bRead = false;
            World->SendAllEndOfFrameUpdates();
            const int32 Captures = bSceneChanged ? 3 : 1;
            for (int32 Pass = 0; Pass < Captures; ++Pass)
            {
                World->Scene->IncrementFrameNumber();
                Camera->CaptureScene();
                bRead = Camera->TextureTarget->GameThread_GetRenderTargetResource()->ReadPixels(Pixels, Flags);
                if (bSceneChanged && Pass == 0)
                {
                    Materials.WarmStreaming();
                }
            }
            if (!bRead || Pixels.Num() != Width * Height)
            {
                Pixels.Reset();
                Reply->SetStringField(TEXT("error"), TEXT("Unreal scene capture did not return RGB"));
            }
            else if (bWantDepth && DepthCapture)
            {
                auto* DepthCam = DepthCapture->GetCaptureComponent2D();
                DepthCam->HiddenActors.Reset();
                if (SkyDome)
                {
                    DepthCam->HiddenActors.Add(SkyDome);
                }
                DepthCam->HiddenComponents.Reset();
                if (Precipitation)
                {
                    DepthCam->HideComponent(Precipitation);
                }
                DepthCam->CaptureScene();
                TArray<FFloat16Color> DepthRaw;
                if (DepthCam->TextureTarget->GameThread_GetRenderTargetResource()->ReadFloat16Pixels(
                        DepthRaw, FReadSurfaceDataFlags(RCM_MinMax))
                    && DepthRaw.Num() == DepthWidth * DepthHeight)
                {
                    const float FarM = static_cast<float>(DepthCam->MaxViewDistanceOverride / 100.0f);
                    const float MaxM = (FarM > 1.0f && FarM < 1000.0f) ? FarM : 160.0f;
                    DepthMeters.SetNumUninitialized(DepthRaw.Num());
                    for (int32 i = 0; i < DepthRaw.Num(); ++i)
                    {
                        const float Cm = DepthRaw[i].R.GetFloat();
                        const float Meters = (FMath::IsFinite(Cm) && Cm > 1.0f) ? (Cm * 0.01f) : MaxM;
                        DepthMeters[i] = FMath::Clamp(Meters, 0.05f, MaxM);
                    }
                }
            }
            Reply->SetNumberField(TEXT("state"), (Updated - Start) * 1000);
            Reply->SetNumberField(TEXT("renderReadback"), (FPlatformTime::Seconds() - Updated) * 1000);
            Reply->SetNumberField(TEXT("actors"), Actors.Num());
            Reply->SetNumberField(TEXT("signals"), Signals.Num());
        }
        LastCaptureTime = FPlatformTime::Seconds();
        return Send(Reply, &Pixels, DepthMeters.Num() ? &DepthMeters : nullptr);
    }

    int32 Socket = -1;
    bool bFastTicks = false;
    double LastCaptureTime = 0;
    bool bReady = false;
    FTSTicker::FDelegateHandle Ticker;
    AUsdStageActor* Stage = nullptr;
    ASceneCapture2D* Capture = nullptr;
    ASceneCapture2D* DepthCapture = nullptr;
    FCityNavMaterials Materials;
    AExponentialHeightFog* Fog = nullptr;
    ASkyAtmosphere* Sky = nullptr;
    AStaticMeshActor* SkyDome = nullptr;
    UMaterialInstanceDynamic* SkyDomeMaterial = nullptr;
    ADirectionalLight* MainSun = nullptr;
    ASkyLight* Ambient = nullptr;
    ADirectionalLight* Fill = nullptr;
    TArray<ADirectionalLight*> SkyFill;
    ASpotLight* Headlight = nullptr;
    TArray<APointLight*> PracticalLights;
    int32 StreetShadowCount = 0;
    TArray<TPair<UPointLightComponent*, float>> LegacyLights;
    UInstancedStaticMeshComponent* Precipitation = nullptr;
    USceneComponent* Robot = nullptr;
    TMap<FString, FCityActor> Actors;
    TArray<FCitySignal> Signals;
    UMaterialInstanceDynamic* WeatherMaterial = nullptr;
    double WeatherTime = 0;
    FVector WeatherEye = FVector::ZeroVector;
    bool bSnow = false;
    double Wind = 0.0;
    double PreviousTick = 0.0;
    FString PreviousStream;
};

IMPLEMENT_MODULE(FCityNavUEModule, CityNavUE)
