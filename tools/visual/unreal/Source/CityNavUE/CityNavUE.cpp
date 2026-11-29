#include "AssetCompilingManager.h"
#include "Components/ExponentialHeightFogComponent.h"
#include "Components/DirectionalLightComponent.h"
#include "Components/InstancedStaticMeshComponent.h"
#include "Components/PointLightComponent.h"
#include "Components/SceneCaptureComponent2D.h"
#include "Components/SkyAtmosphereComponent.h"
#include "Components/SkyLightComponent.h"
#include "Containers/Ticker.h"
#include "Dom/JsonObject.h"
#include "Editor.h"
#include "Editor/EditorPerformanceSettings.h"
#include "EditorViewportClient.h"
#include "Engine/DirectionalLight.h"
#include "Engine/ExponentialHeightFog.h"
#include "Engine/PointLight.h"
#include "Engine/SceneCapture2D.h"
#include "Engine/SkyLight.h"
#include "Engine/StaticMesh.h"
#include "Engine/TextureRenderTarget2D.h"
#include "Engine/World.h"
#include "HAL/PlatformProcess.h"
#include "HAL/IConsoleManager.h"
#include "Modules/ModuleManager.h"
#include "RHI.h"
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
constexpr uint32 MaxControlBytes = 2 * 1024 * 1024;
constexpr double WeatherTileMeters = 26.0;
constexpr double WeatherHeightMeters = 8.0;

double WrapPositive(double Value, double Period)
{
    return Value - FMath::FloorToDouble(Value / Period) * Period;
}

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

struct FCityActor
{
    USceneComponent* Root = nullptr;
    TArray<USceneComponent*> Walk;
    FString Mesh;
    int32 Pose = INDEX_NONE;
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
    bool Send(const TSharedRef<FJsonObject>& Reply, TArray<FColor>* Pixels = nullptr) const
    {
        const int32 Bytes = Pixels ? Pixels->Num() * sizeof(FColor) : 0;
        Reply->SetNumberField(TEXT("bytes"), Bytes);
        FString Message;
        FJsonSerializer::Serialize(Reply, TJsonWriterFactory<>::Create(&Message));
        FTCHARToUTF8 Text(*Message);
        uint32 Size = Text.Length();
        return Transfer(Socket, &Size, sizeof(Size), true)
            && Transfer(Socket, const_cast<ANSICHAR*>(Text.Get()), Size, true)
            && (!Bytes || Transfer(Socket, Pixels->GetData(), Bytes, true));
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
            if (Actor.Mesh.StartsWith(TEXT("pedestrian:")))
            {
                for (int32 Pose = 0; Pose < 9; ++Pose)
                {
                    if (USceneComponent* Part = Component(Path + FString::Printf(TEXT("/P%d"), Pose)))
                    {
                        Part->SetVisibility(false, true);
                        Actor.Walk.Add(Part);
                    }
                }
                if (Actor.Walk.Num() != 9)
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
        const auto& Exposure = *Options.GetObjectField(TEXT("exposure"));
        auto& Post = Capture->GetCaptureComponent2D()->PostProcessSettings;
        const bool bNight = Options.GetBoolField(TEXT("night"));
        const bool bDenseDistrict = Options.GetBoolField(TEXT("denseDistrict"));
        Post.CameraISO = Exposure.GetNumberField(TEXT("iso"));
        Post.CameraShutterSpeed = 1.0 / Exposure.GetNumberField(TEXT("seconds"));
        Post.DepthOfFieldFstop = Exposure.GetNumberField(TEXT("aperture"));
        Post.AutoExposureBias = bNight ? -.26f : bDenseDistrict ? -.50f : -.59f;
        Post.bOverride_ColorGammaShadows = false;
        Post.bOverride_ColorGammaMidtones = false;
        Post.bOverride_ColorGain = false;
        ConfigureSky(World, bNight, bDenseDistrict);
        ConfigureStreetLighting(World, Options);
        const TSharedPtr<FJsonObject>* Look = nullptr;
        if (bDenseDistrict && Options.TryGetObjectField(TEXT("districtLook"), Look))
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
                Density->SetFogDensity(0.25f / Visibility);
                Density->SetFogHeightFalloff(0.02f);
                Density->SetFogMaxOpacity((*Atmosphere)->GetNumberField(TEXT("scatter")));
                Density->SetFogInscatteringColor(FLinearColor(
                    FMath::Pow(Color[0]->AsNumber(), 2.2), FMath::Pow(Color[1]->AsNumber(), 2.2),
                    FMath::Pow(Color[2]->AsNumber(), 2.2)));
            }
            else
            {
                Density->SetFogDensity(0.0f);
            }
        }
        ConfigureWeather(World, Options, Atmosphere ? Atmosphere->Get() : nullptr);
        return true;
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
        const TArray<TSharedPtr<FJsonValue>>* Fixtures = nullptr;
        if (!Options.TryGetArrayField(TEXT("streetFixtures"), Fixtures))
        {
            return;
        }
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
            Light->SetLightColor(FLinearColor(1.0, .61, .30));
            Light->SetAttenuationRadius(100 * Data.GetNumberField(TEXT("range")));
            Light->SetSourceRadius(14);
            PracticalLights.Add(Lamp);
        }
    }

    void ConfigureSky(UWorld* World, bool bNight, bool bDenseDistrict)
    {
        if (!Sky)
        {
            Sky = World->SpawnActor<ASkyAtmosphere>();
            Fill = World->SpawnActor<ADirectionalLight>(FVector::ZeroVector, FRotator(-37, 61, 0));
            for (const float Azimuth : {181.0f, 301.0f})
            {
                SkyFill.Add(World->SpawnActor<ADirectionalLight>(FVector::ZeroVector, FRotator(-47, Azimuth, 0)));
            }
            Ambient = World->SpawnActor<ASkyLight>();
            Ambient->GetLightComponent()->SetMobility(EComponentMobility::Movable);
        }
        UTextureCube* SkyMap = nullptr;
        if (auto* Imported = Cast<USkyLightComponent>(Stage->GetGeneratedComponent(TEXT("/World/Lights/Sky"))))
        {
            SkyMap = bDenseDistrict && !bNight ? Imported->Cubemap.Get() : nullptr;
            Imported->SetVisibility(false);
        }
        if (auto* Horizon = Cast<USkyLightComponent>(Stage->GetGeneratedComponent(TEXT("/World/Lights/Horizon"))))
        {
            Horizon->SetVisibility(false);
        }
        auto* Sun = Cast<UDirectionalLightComponent>(Stage->GetGeneratedComponent(TEXT("/World/Lights/Sun")));
        if (Sun)
        {
            Sun->SetAtmosphereSunLight(true);
        }
        if (auto* Light = Cast<UDirectionalLightComponent>(Fill->GetLightComponent()))
        {
            Light->SetAtmosphereSunLight(!Sun);
            Light->SetCastShadows(false);
            const FLinearColor DayColor = bDenseDistrict ? FLinearColor(.94, .97, 1.0) : FLinearColor(.92, .96, 1.0);
            Light->SetLightColor(bNight ? FLinearColor(.55, .70, 1.0) : DayColor);
            Light->SetIntensity(bNight ? 3.0f : bDenseDistrict ? 220.0f : Sun ? 175.0f : 400.0f);
            Light->SetSpecularScale(bDenseDistrict ? 0.f : 1.f);
        }
        for (int32 Index = 0; Index < SkyFill.Num(); ++Index)
        {
            auto* Support = SkyFill[Index];
            Support->SetActorRotation(FRotator(-47, 181 + 120 * Index, 0));
            auto* Light = CastChecked<UDirectionalLightComponent>(Support->GetLightComponent());
            Light->SetAtmosphereSunLight(false);
            Light->SetCastShadows(false);
            Light->SetLightColor(FLinearColor(.88, .95, 1.0));
            Light->SetIntensity(bNight ? 0.f : bDenseDistrict ? 105.0f : 92.0f);
            Light->SetSpecularScale(bDenseDistrict ? 0.f : 1.f);
        }
        auto* Skylight = Ambient->GetLightComponent();
        Skylight->SourceType = SkyMap ? SLS_SpecifiedCubemap : SLS_CapturedScene;
        Skylight->SetCubemap(SkyMap);
        Skylight->SetIntensity(bNight ? .15f : .65f);
        Skylight->RecaptureSky();
    }

    void ConfigureWeather(UWorld* World, const FJsonObject& Options, const FJsonObject* Atmosphere)
    {
        Drops.Reset();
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
        }
        bSnow = Atmosphere->GetBoolField(TEXT("snow"));
        Wind = Atmosphere->GetNumberField(TEXT("wind"));
        const TCHAR* Shape = bSnow ? TEXT("/Engine/BasicShapes/Sphere.Sphere") : TEXT("/Engine/BasicShapes/Cube.Cube");
        Precipitation->SetStaticMesh(LoadObject<UStaticMesh>(nullptr, Shape));
        const int32 Count = FMath::Clamp(FMath::RoundToInt32(Atmosphere->GetNumberField(TEXT("rain")) * 280), 0, 1000);
        const uint32 Seed = static_cast<uint32>(Options.GetNumberField(TEXT("seed")));
        FRandomStream Random(static_cast<int32>(Seed));
        for (int32 Index = 0; Index < Count; ++Index)
        {
            Drops.Add(FVector(Random.FRand() * WeatherTileMeters, Random.FRand() * WeatherTileMeters,
                             Random.FRand() * WeatherHeightMeters));
            Precipitation->AddInstance(FTransform::Identity);
        }
        WeatherTransforms.SetNumUninitialized(Count);
    }

    void UpdateWeather(const FVector& Eye, double Seconds)
    {
        if (Drops.IsEmpty())
        {
            return;
        }
        const FVector Scale = bSnow ? FVector(.026) : FVector(.004, .004, .12);
        const FRotator Rotation(0, 0, bSnow ? 0 : 32 * Wind);
        const FVector CameraMeters = Eye / 100;
        const double Half = WeatherTileMeters / 2;
        for (int32 Index = 0; Index < Drops.Num(); ++Index)
        {
            const FVector& Drop = Drops[Index];
            const FVector Meters(
                CameraMeters.X + WrapPositive(Drop.X + Seconds * Wind * 4 - CameraMeters.X + Half, WeatherTileMeters) - Half,
                CameraMeters.Y + WrapPositive(Drop.Y - CameraMeters.Y + Half, WeatherTileMeters) - Half,
                WrapPositive(Drop.Z - Seconds * (bSnow ? 1.3 : 7.5), WeatherHeightMeters));
            WeatherTransforms[Index] = FTransform(Rotation, 100 * Meters, Scale);
        }
        Precipitation->BatchUpdateInstancesTransforms(0, WeatherTransforms, false, false, true);
        Precipitation->MarkRenderInstancesDirty();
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
        UpdateWeather(Eye, Tick * .05);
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
                const int32 Pose = Row.GetIntegerField(TEXT("walkPose"));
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
        Capture = World->SpawnActor<ASceneCapture2D>();
        auto* Camera = Capture->GetCaptureComponent2D();
        Camera->bCaptureEveryFrame = false;
        Camera->bCaptureOnMovement = false;
        Camera->bAlwaysPersistRenderingState = true;
        Camera->CaptureSource = SCS_FinalColorLDR;
        Camera->PostProcessBlendWeight = 1;
        Camera->ShowFlags.SetEyeAdaptation(true);
        Camera->ShowFlags.SetAtmosphere(true);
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
        const double Start = FPlatformTime::Seconds();
        const TSharedPtr<FJsonObject>* Scene = nullptr;
        const bool bSceneChanged = Job->TryGetObjectField(TEXT("open"), Scene);
        if (bSceneChanged && !Open(World, **Scene))
        {
            Reply->SetStringField(TEXT("error"), TEXT("Unreal USD importer did not bind all CityNav prims"));
        }
        else if (!Update(*Job->GetObjectField(TEXT("state"))))
        {
            Reply->SetBoolField(TEXT("invalid"), true);
        }
        else
        {
            // The private capture socket also lets the calibration tool test lighting on one loaded stage.
            const TSharedPtr<FJsonObject>* Calibration = nullptr;
            if (Job->TryGetObjectField(TEXT("calibration"), Calibration))
            {
                ApplyDistrictLook(**Calibration);
            }
            const double Updated = FPlatformTime::Seconds();
            auto* Camera = Capture->GetCaptureComponent2D();
            if (bSceneChanged)
            {
                FAssetCompilingManager::Get().FinishAllCompilation();
                if (GShaderCompilingManager)
                {
                    GShaderCompilingManager->FinishAllCompilation();
                }
            }
            FReadSurfaceDataFlags Flags(RCM_UNorm);
            Flags.SetLinearToGamma(false);
            bool bRead = false;
            const int32 Captures = bSceneChanged ? 3 : 1;
            for (int32 Pass = 0; Pass < Captures; ++Pass)
            {
                Camera->CaptureScene();
                bRead = Camera->TextureTarget->GameThread_GetRenderTargetResource()->ReadPixels(Pixels, Flags);
            }
            if (!bRead || Pixels.Num() != Width * Height)
            {
                Pixels.Reset();
                Reply->SetStringField(TEXT("error"), TEXT("Unreal scene capture did not return RGB"));
            }
            Reply->SetNumberField(TEXT("state"), (Updated - Start) * 1000);
            Reply->SetNumberField(TEXT("gpu"), (FPlatformTime::Seconds() - Updated) * 1000);
            Reply->SetNumberField(TEXT("actors"), Actors.Num());
            Reply->SetNumberField(TEXT("signals"), Signals.Num());
        }
        return Send(Reply, &Pixels);
    }

    int32 Socket = -1;
    bool bReady = false;
    FTSTicker::FDelegateHandle Ticker;
    AUsdStageActor* Stage = nullptr;
    ASceneCapture2D* Capture = nullptr;
    AExponentialHeightFog* Fog = nullptr;
    ASkyAtmosphere* Sky = nullptr;
    ASkyLight* Ambient = nullptr;
    ADirectionalLight* Fill = nullptr;
    TArray<ADirectionalLight*> SkyFill;
    TArray<APointLight*> PracticalLights;
    TArray<TPair<UPointLightComponent*, float>> LegacyLights;
    UInstancedStaticMeshComponent* Precipitation = nullptr;
    USceneComponent* Robot = nullptr;
    TMap<FString, FCityActor> Actors;
    TArray<FCitySignal> Signals;
    TArray<FVector> Drops;
    TArray<FTransform> WeatherTransforms;
    bool bSnow = false;
    double Wind = 0.0;
    double PreviousTick = 0.0;
    FString PreviousStream;
};

IMPLEMENT_MODULE(FCityNavUEModule, CityNavUE)
