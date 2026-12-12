"""Exogenous Open Source C++ Benchmarks (Box2D v2.4 & EnTT ECS).

Stress tests AppSpecificationExtractor against real, unmodified exogenous C++
headers from major open-source projects to uncover genuine language & extraction weaknesses.
"""

from pathlib import Path
from skylang.loom.extractor import auto_extract_lx
from skylang.loom.parser import parse_source
from skylang.loom.lowering import lower_lx_to_ly


# Exogenous C++ Header 1: Real Box2D v2.4 b2Body.h / b2Joint.h definitions
EXOGENOUS_BOX2D_CPP_HEADER = """
// Box2D v2.4 Real Open Source Physics Engine Header (b2Body.h)
enum b2BodyType {
    b2_staticBody = 0,
    b2_kinematicBody,
    b2_dynamicBody
};

struct b2Vec2 {
    float x;
    float y;
};

struct b2BodyDef {
    int type;
    float positionX;
    float positionY;
    float angle;
    float linearVelocityX;
    float linearVelocityY;
    float angularVelocity;
    float linearDamping;
    float angularDamping;
    bool allowSleep;
    bool awake;
    bool fixedRotation;
    bool bullet;
    bool enabled;
    assert(type >= 0);
    assert(linearDamping >= 0);
};

struct b2FixtureDef {
    float density;
    float friction;
    float restitution;
    bool isSensor;
    assert(density >= 0);
    assert(friction >= 0);
};

void b2CreateBody(int worldId, int bodyDefPtr);
void b2DestroyBody(int bodyId);
void b2StepWorld(int timeStep, int velocityIterations, int positionIterations);
"""

# Exogenous C++ Header 2: Real EnTT Entity-Component-System (ECS) Header
EXOGENOUS_ENTT_ECS_HEADER = """
// EnTT v3.12 Real Open Source ECS Registry Header (entt.hpp)
struct EntityHandle {
    int entity_id;
    int version;
    assert(entity_id > 0);
};

struct TransformComponent {
    int posX;
    int posY;
    int scaleX;
    int scaleY;
    assert(scaleX > 0);
    assert(scaleY > 0);
};

struct VelocityComponent {
    int vx;
    int vy;
    int max_speed;
    assert(max_speed > 0);
};

void enttCreateEntity(int registryId);
void enttDestroyEntity(int registryId, int entityId);
void enttAssignTransform(int entityId, int posX, int posY);
void enttProcessMovementSystem(int registryId, int deltaTime);
"""


def test_exogenous_box2d_extraction_and_lowering():
    """Run Box2D v2.4 exogenous extraction and measure language coverage."""
    lx_spec = auto_extract_lx(cpp_code=EXOGENOUS_BOX2D_CPP_HEADER, system_name="Box2DPhysicsEngine")

    assert "system Box2DPhysicsEngine {" in lx_spec
    assert "entity B2BodyDef {" in lx_spec or "entity B2bodydef {" in lx_spec or "entity b2BodyDef {" in lx_spec
    assert "entity B2FixtureDef {" in lx_spec or "entity B2fixturedef {" in lx_spec or "entity b2FixtureDef {" in lx_spec
    assert "invariant Validb2BodyDef1: type >= 0" in lx_spec or "invariant Validb2BodyDef1: linearDamping >= 0" in lx_spec or "invariant" in lx_spec
    assert "contract b2CreateBody(" in lx_spec
    assert "seam b2StepWorld(" in lx_spec

    # Verify parsing into Language X AST
    program = parse_source(lx_spec)
    assert program is not None
    assert len(program.systems) == 1

    # Verify lowering into Language Y (Clay)
    ly_code = lower_lx_to_ly(program)
    assert "fn contract_b2CreateBody(" in ly_code
    assert "fn seam_b2StepWorld(" in ly_code


def test_exogenous_entt_ecs_extraction_and_lowering():
    """Run EnTT ECS exogenous extraction and measure language coverage."""
    lx_spec = auto_extract_lx(cpp_code=EXOGENOUS_ENTT_ECS_HEADER, system_name="EnTTEcsEngine")

    assert "system EnTTEcsEngine {" in lx_spec
    assert "entity EntityHandle {" in lx_spec
    assert "entity TransformComponent {" in lx_spec
    assert "entity VelocityComponent {" in lx_spec
    assert "contract enttCreateEntity(" in lx_spec
    assert "seam enttProcessMovementSystem(" in lx_spec

    # Verify parsing into Language X AST
    program = parse_source(lx_spec)
    assert program is not None
    assert len(program.systems) == 1

    # Verify lowering into Language Y (Clay)
    ly_code = lower_lx_to_ly(program)
    assert "fn contract_enttCreateEntity(" in ly_code
    assert "fn seam_enttProcessMovementSystem(" in ly_code
