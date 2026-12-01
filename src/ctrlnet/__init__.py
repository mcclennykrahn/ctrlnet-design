"""ctrlnet: 平面控制网精度估算与优化设计 MVP 计算核心。"""

from __future__ import annotations

from typing import Any

__version__ = "0.8.0"

from .exceptions import CtrlnetError, PackageError, RegistrationError
from .adjustment import (
    AdjustmentResult,
    AdjustmentError,
    RankDeficientError,
    InvalidGeometryError,
    InvalidPrecisionError,
    solve,
)
from .datum import (
    Datum,
    FixedDatum,
    FreeDatum,
    MinimalDatum,
    WeightedDatum,
    normalize_datum,
)
from .design import (
    DesignSystem,
    ObservationBlock,
    ParameterIndex,
    build_design,
    build_parameter_index,
    whiten,
)
from .examples import section13_added, section13_base
from .model import (
    Angle,
    Azimuth,
    CoordinateConstraint,
    Direction,
    Distance,
    GnssBaseline2D,
    Network,
    Observation,
    Point,
    Scenario,
)
from .precision import (
    CHI2_2_95,
    K95,
    EdgePrecision,
    ErrorEllipse,
    PointPrecision,
    PrecisionResult,
    analyze_precision,
    confidence_scale,
    edge_gradient,
    edge_precision,
    edge_precisions,
    ellipse_from_cov,
    point_precision,
    point_precisions,
    weakest_edge,
    weakest_point,
)
from .reliability import (
    LAMBDA0_DEFAULT,
    ReliabilityRecord,
    ReliabilityResult,
    analyze_reliability,
    mdb_values,
    noncentrality,
    lambda0,
    redundancy_numbers,
    w_test,
)

from .robust import (
    DEFAULT_ALPHA,
    DEFAULT_HUBER_C,
    DEFAULT_IGG_K0,
    DEFAULT_IGG_K1,
    DEFAULT_W_CRITICAL,
    BlunderSpec,
    DataSnoopingResult,
    EstimationResult,
    GlobalTestResult,
    ObservationDataset,
    SimulatedObservation,
    SnoopingRound,
    chi2_cdf,
    chi2_critical,
    chi2_sf,
    data_snooping,
    estimate,
    estimate_network,
    global_model_test,
    huber_estimate,
    igg3_estimate,
    least_squares,
    robust_estimate,
    simulate_leveling,
    simulate_observations,
    simulate_planar,
    student_t_sf,
    t_critical,
)

from .registration import (
    ControlPoint,
    RegistrationResult,
    read_world_file,
    register_affine,
    register_image,
    transform_points,
    world_file_path,
    write_world_file,
)
from .terrain import (
    DEFAULT_CLEARANCE,
    DEFAULT_INSTRUMENT_HEIGHT,
    DEFAULT_K,
    DEFAULT_R,
    DEFAULT_TARGET_HEIGHT,
    AffineTransform,
    DEM,
    IntervisibilityResult,
    Profile,
    contours,
    curvature_refraction_correction,
    hillshade,
    line_of_sight_height,
)

from .leveling import (
    HeightDifference,
    HeightNetwork,
    HeightObservation,
    LevelingNetwork,
    LevelingObservation,
    LevelingObservationRecord,
    LevelingPoint,
    LevelingPointPrecision,
    LevelingReliabilityResult,
    LevelingResult,
    RelativeHeightPrecision,
    TrigHeight,
    analyze_height_reliability,
    analyze_leveling_reliability,
    leveling,
    plot_leveling_network,
    solve_height_network,
    solve_leveling,
)

from .gnss import (
    GnssCovarianceBlock,
    WGS84_A,
    WGS84_B,
    WGS84_E2,
    WGS84_F,
    EGMGrid,
    GeoidControlPoint,
    GeoidFit,
    GeoidFitResult,
    GnssAdjustmentResult,
    GnssBaseline,
    GnssBaseline3D,
    GnssBaselinePrecision,
    GnssDesignSystem,
    GnssNetwork,
    GnssNetwork3D,
    GnssParameterIndex,
    GnssPoint,
    GnssPoint3D,
    GnssPointPrecision,
    covariance_ecef_to_enu,
    covariance_enu_to_ecef,
    ecef_to_enu,
    ecef_to_enu_matrix,
    ecef_to_geodetic,
    enu_to_ecef,
    enu_to_ecef_matrix,
    fit_geoid,
    fit_geoid_model,
    fit_geoid_plane,
    fit_height_anomaly,
    geodetic_to_ecef,
    geodetic_to_enu,
    gnss,
    solve_gnss,
    solve_gnss_network,
)

__all__ = [
    "__version__",
    # model
    "Point",
    "Distance",
    "Direction",
    "Angle",
    "Azimuth",
    "GnssBaseline2D",
    "CoordinateConstraint",
    "Network",
    "Scenario",
    "Observation",
    # design
    "ParameterIndex",
    "ObservationBlock",
    "DesignSystem",
    "build_parameter_index",
    "build_design",
    "whiten",
    # datum
    "Datum",
    "FixedDatum",
    "WeightedDatum",
    "MinimalDatum",
    "FreeDatum",
    "normalize_datum",
    # adjustment
    "AdjustmentResult",
    "AdjustmentError",
    "CtrlnetError",
    "RegistrationError",
    "PackageError",
    "RankDeficientError",
    "InvalidGeometryError",
    "InvalidPrecisionError",
    "solve",
    # precision
    "CHI2_2_95",
    "K95",
    "ErrorEllipse",
    "PointPrecision",
    "EdgePrecision",
    "PrecisionResult",
    "analyze_precision",
    "point_precision",
    "point_precisions",
    "edge_precision",
    "edge_precisions",
    "edge_gradient",
    "confidence_scale",
    "ellipse_from_cov",
    "weakest_point",
    "weakest_edge",
    # reliability
    "LAMBDA0_DEFAULT",
    "noncentrality",
    "lambda0",
    "ReliabilityRecord",
    "ReliabilityResult",
    "analyze_reliability",
    "redundancy_numbers",
    "mdb_values",
    "w_test",
    # robust / data snooping
    "DEFAULT_ALPHA",
    "DEFAULT_W_CRITICAL",
    "DEFAULT_HUBER_C",
    "DEFAULT_IGG_K0",
    "DEFAULT_IGG_K1",
    "BlunderSpec",
    "SimulatedObservation",
    "ObservationDataset",
    "EstimationResult",
    "GlobalTestResult",
    "SnoopingRound",
    "DataSnoopingResult",
    "simulate_observations",
    "simulate_planar",
    "simulate_leveling",
    "estimate_network",
    "least_squares",
    "estimate",
    "global_model_test",
    "data_snooping",
    "robust_estimate",
    "huber_estimate",
    "igg3_estimate",
    "chi2_cdf",
    "chi2_sf",
    "chi2_critical",
    "student_t_sf",
    "t_critical",
    # examples
    "section13_base",
    "section13_added",
    # leveling / height network
    "LevelingPoint",
    "HeightDifference",
    "LevelingObservation",
    "HeightObservation",
    "TrigHeight",
    "LevelingNetwork",
    "HeightNetwork",
    "LevelingPointPrecision",
    "RelativeHeightPrecision",
    "LevelingObservationRecord",
    "LevelingReliabilityResult",
    "LevelingResult",
    "solve_leveling",
    "solve_height_network",
    "leveling",
    "analyze_leveling_reliability",
    "analyze_height_reliability",
    "plot_leveling_network",
]

__all__ += [
    "WGS84_A",
    "WGS84_F",
    "WGS84_B",
    "WGS84_E2",
    "geodetic_to_ecef",
    "ecef_to_geodetic",
    "ecef_to_enu_matrix",
    "enu_to_ecef_matrix",
    "ecef_to_enu",
    "enu_to_ecef",
    "geodetic_to_enu",
    "covariance_enu_to_ecef",
    "covariance_ecef_to_enu",
    "GnssPoint",
    "GnssBaseline",
    "GnssNetwork",
    "GnssPoint3D",
    "GnssBaseline3D",
    "GnssNetwork3D",
    "GnssParameterIndex",
    "GnssDesignSystem",
    "GnssPointPrecision",
    "GnssBaselinePrecision",
    "GnssAdjustmentResult",
    "solve_gnss",
    "solve_gnss_network",
    "gnss",
    "GeoidControlPoint",
    "GeoidFitResult",
    "fit_height_anomaly",
    "fit_geoid",
    "fit_geoid_model",
    "fit_geoid_plane",
    "GeoidFit",
    "EGMGrid",
]

from .compare import (
    Comparison,
    EdgeComparison,
    PlanMetrics,
    PointComparison,
    compare,
    compare_scenarios,
)
from .optimize import (
    CRITERIA,
    Candidate,
    CostModel,
    ExactOptimizationResult,
    ObjectiveMetrics,
    OptimizationResult,
    OptimizationStep,
    SwapStep,
    brute_force_optimize,
    exact_optimize,
    exhaustive_optimize,
    greedy_optimize,
    local_search_optimize,
    milp_available,
    milp_optimize,
    optimize,
)
from .plot import plot_network
from .report import (
    format_edge_table,
    format_precision_table,
    format_reliability_table,
    format_report,
    report,
)

__all__ += [
    "ControlPoint",
    "RegistrationResult",
    "register_affine",
    "register_image",
    "read_world_file",
    "write_world_file",
    "world_file_path",
    "transform_points",
]

__all__ += [
    "AffineTransform",
    "DEM",
    "Profile",
    "IntervisibilityResult",
    "DEFAULT_K",
    "DEFAULT_R",
    "DEFAULT_CLEARANCE",
    "DEFAULT_INSTRUMENT_HEIGHT",
    "DEFAULT_TARGET_HEIGHT",
    "curvature_refraction_correction",
    "line_of_sight_height",
    "hillshade",
    "contours",
]

__all__ += [
    "PlanMetrics",
    "PointComparison",
    "EdgeComparison",
    "Comparison",
    "compare",
    "compare_scenarios",
    "Candidate",
    "CostModel",
    "CRITERIA",
    "ObjectiveMetrics",
    "OptimizationStep",
    "SwapStep",
    "OptimizationResult",
    "ExactOptimizationResult",
    "optimize",
    "greedy_optimize",
    "local_search_optimize",
    "exact_optimize",
    "exhaustive_optimize",
    "brute_force_optimize",
    "milp_optimize",
    "milp_available",
    "plot_network",
    "format_precision_table",
    "format_edge_table",
    "format_reliability_table",
    "format_report",
    "report",
]

from .store import (
    ProjectStore as ProjectDatabase,
    create_scenario as create_store_scenario,
    get_or_compute_result,
    list_scenarios as list_store_scenarios,
    load_project,
    save_project,
    snapshot as create_snapshot,
)

__all__ += [
    "ProjectDatabase",
    "save_project",
    "load_project",
    "create_store_scenario",
    "list_store_scenarios",
    "create_snapshot",
    "get_or_compute_result",
]

from .geodesy import (
    Ellipsoid,
    GeodesicResult,
    central_meridian,
    compare_geodesic_and_plane,
    gauss_forward,
    gauss_inverse,
    geodesic_inverse,
    get_ellipsoid,
)
from .thesis import (
    GRADE_TABLE,
    GRADES,
    RHO_ARCSEC,
    ControlGrade,
    ThesisEllipse,
    ThesisNetworkResult,
    build_angle_network,
    build_network as build_thesis_network,
    distance_sigma_m,
    distance_sigma_mm,
    error_ellipse,
    export_angle_topology,
    export_coordinate_text,
    get_grade,
    parse_angle_topology,
    parse_coordinate_text,
    suggest_grade,
    thesis_edge_denominator,
)

__all__ += [
    "RHO_ARCSEC",
    "Ellipsoid",
    "GRADES",
    "GRADE_TABLE",
    "ControlGrade",
    "GeodesicResult",
    "ThesisEllipse",
    "ThesisNetworkResult",
    "get_ellipsoid",
    "central_meridian",
    "gauss_forward",
    "gauss_inverse",
    "geodesic_inverse",
    "compare_geodesic_and_plane",
    "get_grade",
    "suggest_grade",
    "distance_sigma_mm",
    "distance_sigma_m",
    "export_angle_topology",
    "parse_angle_topology",
    "export_coordinate_text",
    "parse_coordinate_text",
    "error_ellipse",
    "build_angle_network",
    "build_thesis_network",
    "thesis_edge_denominator",
]


from .projection import (
    DEFAULT_FALSE_EASTING as PROJECTION_FALSE_EASTING,
    DEFAULT_ZONE_WIDTH,
    GAUSS_SCALE_FACTOR,
    SCALE_WARNING_PPM,
    UTM_SCALE_FACTOR,
    GeoPoint,
    PointZoneInfo,
    ProjectionSpec,
    ReductionFactors,
    ZoneCheck,
    azimuth_grid_to_true,
    azimuth_true_to_grid,
    check_cross_zone,
    convergence,
    grid_to_ground,
    ground_to_grid,
    height_reduction_factor,
    local_curvature_radius,
    mean_projection_scale,
    meridian_convergence,
    point_scale_factor,
    project_zone_check,
    reduction_factors,
    scale_factor,
    zone_central_meridian,
    zone_number,
)

__all__ += [
    "DEFAULT_ZONE_WIDTH",
    "UTM_SCALE_FACTOR",
    "GAUSS_SCALE_FACTOR",
    "SCALE_WARNING_PPM",
    "PROJECTION_FALSE_EASTING",
    "ProjectionSpec",
    "ReductionFactors",
    "GeoPoint",
    "PointZoneInfo",
    "ZoneCheck",
    "zone_number",
    "zone_central_meridian",
    "local_curvature_radius",
    "point_scale_factor",
    "scale_factor",
    "meridian_convergence",
    "convergence",
    "azimuth_true_to_grid",
    "azimuth_grid_to_true",
    "height_reduction_factor",
    "reduction_factors",
    "grid_to_ground",
    "ground_to_grid",
    "mean_projection_scale",
    "check_cross_zone",
    "project_zone_check",
]

# 工程包 API 采用惰性导入：既方便 ``ctrlnet.export_project_package`` 调用，
# 又避免 ``python -m ctrlnet.package`` 在包初始化阶段提前加载模块。
def export_project_package(*args: Any, **kwargs: Any) -> Any:
    from .package import export_project_package as _export

    return _export(*args, **kwargs)


def import_project_package(*args: Any, **kwargs: Any) -> Any:
    from .package import import_project_package as _import

    return _import(*args, **kwargs)


def inspect_project_package(*args: Any, **kwargs: Any) -> Any:
    from .package import inspect_project_package as _inspect

    return _inspect(*args, **kwargs)


def read_manifest(*args: Any, **kwargs: Any) -> Any:
    from .package import read_manifest as _read

    return _read(*args, **kwargs)


__all__ += [
    "export_project_package",
    "import_project_package",
    "inspect_project_package",
    "read_manifest",
]

from .pareto import ParetoResult, pareto_frontier
__all__ += ["ParetoResult", "pareto_frontier"]

__all__.append("GnssCovarianceBlock")
