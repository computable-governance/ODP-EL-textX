/*
 * ================================================================
 * ecommerce_scenario.el
 * ODP Enterprise Language DSL — a widget seller, its electronic
 * system, its customers and its suppliers
 *
 * The seller, e.com, takes orders through an electronic system (the
 * e-system) whose subsystems ship, purchase, keep stock and guard
 * security. A customer firm orders through a computer system of its own.
 *
 * The scenario follows the first worked example of the ODP enterprise
 * language standard (ISO/IEC 15414): the e-commerce system of a widget
 * seller.
 *
 * The scenario in one line: the firm's system orders, the seller's
 * shipping subsystem delivers, and the firm pays.
 *
 *   placeOrder -> deliveryBurden -> deliverWidgets
 *              -> paymentBurden  -> payForOrder
 *
 * What runs, and what is specification only
 *   Runs: roles and who fills them, actions, preconditions, burdens,
 *   permits, embargoes, deadlines, violation responses, declared
 *   breaches, revoking the ordering authority, assigning a supplier.
 *
 *   Specification only (parsed and validated; the engine and the
 *   verifier do not read it): invariants, processes and steps,
 *   interactions between communities, the control a domain has over its
 *   objects, capability and relation rules, normative policies, the
 *   prescriptions, declarations and evaluation at the end, and the
 *   creation and ending of the just-in-time community.
 *
 * Facts the caller reports
 *   The language has no time of day and no arithmetic between two
 *   times. "Before 4 PM", "within 24 hours of the scheduled shipping"
 *   and "more than 60 days late" are therefore preconditions whose truth
 *   the caller reports with the action.
 *
 * Time
 *   Every duty has discharge_mode: eventual, so a missed deadline is
 *   found and answered rather than made impossible.
 *
 * All parties and values are illustrative.
 * ================================================================
 */

enterprise specification WidgetCommerce
    description: "A widget seller, its electronic system, its customers and its suppliers"
    field_of_application: "Business-to-business sale of widgets"
    scope: "Ordering, shipping, payment, replenishment and their accountability"


// ================================================================
// PARTIES, AGENTS AND OBJECTS
// Parties are people and firms: they can be accountable. Agents act for
// a party and are never the last answer to "who is accountable?".
// ================================================================

party ECom
    description: "The seller firm, e.com" {
    principal_of ESystem
}

party FulfilmentExecutive
    description: "Executive over purchasing and shipping; also the shipping manager"

party CIO
    description: "Chief information officer; answers for security"

party CFO
    description: "Chief financial officer; sets the credit policy"

party ManagerPat
    description: "A manager of e.com who also buys widgets"

party AuditorLee
    description: "The auditor; may never be a customer"

party PurchasingAgent
    description: "The employee who decides which supplier is assigned" {
    // In force only once the auditor opens an investigation.
    holds supplierAssignmentEmbargo
}

party SalaryAdministrator
    description: "Keeps the salary records"

party BuyerFirm
    description: "A customer firm" {
    principal_of BuyerSystem
}

party WidgetSupplier
    description: "A favoured widget supplier"

agent BuyerSystem
    description: "The buying firm's computer system: an agent acting for the firm" {
    delegated_from BuyerFirm
}

agent ESystem
    description: "The e-system: takes orders for the seller" {
    delegated_from ECom
}

agent PurchasingSubsystem
    description: "Sends orders to suppliers and contacts their systems" {
    // In force only once the security subsystem quarantines the supplier
    // system that has been taken over.
    holds zombieContactEmbargo
    delegated_from ECom
}

agent ShippingSubsystem
    description: "Schedules and delivers orders; acts under deliveryToShipping"

agent AdministrationSubsystem
    description: "Records transactions and receives goods" {
    delegated_from ECom
}

agent InventorySubsystem
    description: "Keeps the inventory and reports it as assets" {
    delegated_from ECom
}

agent SecuritySubsystem
    description: "Controls security for the chief information officer" {
    delegated_from CIO
}

agent CreditHistorySubsystem
    description: "May change credit rules within the credit policy" {
    delegated_from CFO
}

agent DatabaseAdminProgram
    description: "May display records only as part of a test" {
    delegated_from ECom
}

agent PriceSelector
    description: "Chooses prices; acts under pricingToPriceSelector"

agent MarketAnalysisSubsystem
    description: "Analyses the market; acts under marketAnalysis"

agent SupplierSystemA
    description: "The supplier's computer system" {
    delegated_from WidgetSupplier
}

active_object RatingService
    description: "Ranks suppliers and sellers"

active_object RatingMonitor
    description: "Passes ranking information between communities"

artefact_object Widget
artefact_object OrderRecord
artefact_object SalaryRecord
artefact_object SupplierOrder


// ================================================================
// BURDENS
// ================================================================

// ---- The order line: deliver, then pay -------------------------

burden deliveryBurden {
    for_action: "deliverWidgets"
    state: pending
    deadline: "5 days"
    triggered_by: orderPlaced
    discharged_by: widgetsDelivered
    discharge_mode: eventual
    priority: high
    description: "Deliver the ordered widgets"
}

burden paymentBurden {
    for_action: "payForOrder"
    state: pending
    deadline: "30 days"
    triggered_by: widgetsDelivered
    discharged_by: orderPaid
    discharge_mode: eventual
    priority: high
    description: "Pay for the delivered widgets"
}

// ---- Duties an action creates ----------------------------------
// These five have no commitment, so the model built before any action
// has no obligation for them and the validator says so
// ([W-burden-not-modelled]). A model built from a running system sees
// each one once the action that creates it has run.

// "The same day" is written as 8 hours: exact for an order accepted at
// 4 PM, stricter than the same day for an earlier one.
burden sameDayShipmentBurden {
    for_action: "scheduleShipment"
    state: active
    deadline: "8 hours"
    discharge_mode: eventual
    priority: critical
    description: "Schedule in-stock widgets for shipment the same day"
}

burden replenishBurden {
    for_action: "sendSupplierOrder"
    state: active
    deadline: "2 days"
    discharge_mode: eventual
    description: "Order more stock from the supplier"
}

burden adjustInventoryBurden {
    for_action: "adjustInventory"
    state: active
    deadline: "1 day"
    discharge_mode: eventual
    description: "Receiving, first chain: add the goods to the inventory"
}

burden adjustOrdersBurden {
    for_action: "adjustOutstandingOrders"
    state: active
    deadline: "1 day"
    discharge_mode: eventual
    description: "Receiving, second chain: take the goods off the outstanding orders"
}

burden restockingFeeBurden {
    for_action: "payRestockingFee"
    state: active
    deadline: "30 days"
    discharge_mode: eventual
    description: "The debt a late cancellation creates; the amount is not computed"
}

// ---- Analysing the market for the price selector ---------------

burden marketAnalysisBurden {
    for_action: "analyseMarket"
    state: pending
    deadline: "7 days"
    triggered_by: priceReviewDue
    discharge_mode: eventual
    priority: low
    description: "Analyse the market when a price review is due"
}

// ---- Duties a violation creates --------------------------------

burden missedShipmentReviewBurden {
    for_action: "reviewMissedShipment"
    state: active
    deadline: "1 day"
    discharge_mode: eventual
    description: "Review a shipment that was not scheduled the same day"
}

burden lateDeliveryReviewBurden {
    for_action: "reviewLateDelivery"
    state: active
    deadline: "2 days"
    discharge_mode: eventual
    description: "Review a delivery that was not made in time"
}

burden overduePaymentBurden {
    for_action: "pursueOverduePayment"
    state: active
    deadline: "10 days"
    discharge_mode: eventual
    description: "Pursue a payment that was not made in time"
}


// ================================================================
// PERMITS AND EMBARGOES
// An action that requires a permit is prohibited to everyone who does not
// hold it. That is how "prohibited unless permitted" is written here: an
// embargo on the action would also stop the permit's holders.
//
// Only orderPermit names its action. Naming one lets the verifier model
// the act, which roughly doubles the model each time. The other permits
// are enforced just the same through requires_permit.
// ================================================================

permit orderPermit {
    for_action: "placeOrder"
    state: active
    description: "Place orders for the buying firm"
}

permit examineRecordPermit {
    state: active
    description: "Examine any record"
}

permit salaryRecordPermit {
    state: active
    description: "Display a salary record"
}

permit testDisplayPermit {
    state: active
    description: "Display a record as part of a test"
}

permit outsideContactPermit {
    state: active
    description: "Contact systems outside the firm"
}

permit feePermit {
    state: active
    description: "Charge the restocking fee"
}

permit cancelContractPermit {
    state: active
    description: "Cancel a contract for the seller"
}

permit backOrderPolicyPermit {
    state: active
    description: "Set the back-order policy"
}

permit breachDeclarationPermit {
    state: active
    description: "Declare that a rule was broken"
}

permit creditRulePermit {
    state: active
    description: "Change credit rules within the credit policy"
}

embargo orderingEmbargo {
    for_action: "placeOrder"
    state: pending
    description: "No orders once the ordering authority is withdrawn"
}

embargo supplierAssignmentEmbargo {
    for_action: "assignWidgetSupplier"
    state: pending
    description: "An employee under investigation assigns no new supplier"
}

// An embargo names an action, not the other party. Each supplier system
// therefore has a contact action of its own.
embargo zombieContactEmbargo {
    for_action: "contactSupplierSystemA"
    state: pending
    description: "No contact with a supplier system that has been taken over"
}

token_group orderTokens {
    member: deliveryBurden
    member: paymentBurden
}


// ================================================================
// POLICIES
// Values and envelopes are validated. No act in this file changes a
// value: setBackOrderPolicy is an ordinary permitted action.
// ================================================================

options BackOrderChoice [allowForFavoured, cancelAll, allowForAll]
options CreditTerms [standardTerms, prepaidOnly]

policy backOrderPolicy: BackOrderChoice {
    description: "What happens when not all items of an order are available"
    initial_value: allowForFavoured
    envelope { one of [allowForFavoured, cancelAll, allowForAll] }
    affects action endOrderProcessing
    setting_behaviour {
        description: "The shipping manager performs setBackOrderPolicy"
        who_can_change: "shippingManagerRole"
    }
    enforcement policed pessimistic mechanism: "The order taker reads the value before ending an order"
}

policy creditPolicy: CreditTerms {
    description: "The terms on which customer firms may buy"
    initial_value: standardTerms
    envelope { one of [standardTerms, prepaidOnly] }
    affects action placeOrder
    setting_behaviour { who_can_change: "CFO" }
    enforcement policed pessimistic mechanism: "Checked before an order is accepted"
}

// The three values below are recorded beside the actions they concern.
// The caller applies them and reports the result as a fact.
policy restockingFee: percentage {
    description: "The share of the price owed on a late cancellation"
    initial_value: 5%
    affects action chargeRestockingFee
}

policy cancellationWindow: duration {
    description: "How close to the scheduled shipping a cancellation is late"
    initial_value: 24 hours
    affects action chargeRestockingFee
}

policy automaticFeeThreshold: duration {
    description: "How late a customer's receivables are before the fee is automatic"
    initial_value: 60 days
    affects action chargeRestockingFeeAutomatically
}

policy defaultRecordProhibition: string {
    initial_value: "prohibited unless permitted"
    prohibition on displaySalaryRecord: "Only the salary administrator, the auditor and the employee's manager"
    affects action displaySalaryRecord
}

policy supplyTerms: string {
    initial_value: "supply community terms"
    obligation on ESystem: "Follow the supply community's ordering terms"
    affects object ESystem
}

normative_policy customerAgreementTerms {
    description: "Privacy, returns and payment provisions gathered from the legal agreement"
    source: "The seller's legal agreement with its customers"
    kind: contractual
    enforcement: policed pessimistic
}


// ================================================================
// THE COMMERCE COMMUNITY
// ================================================================

contract community commerceCommunity
    description: "Customers, the seller and its electronic system"
{
    // "Every party ends up satisfied" is measured as delivered and paid.
    objective: "Goods are exchanged and every party ends up satisfied"
        satisfaction: all_discharged(orderTokens)

    event orderPlaced
    event widgetsDelivered
    event orderPaid

    invariant customerPrivacy: "Customer information is used only to fill orders"
    invariant honestRepresentation: "Goods are described truthfully"
    invariant dissatisfactionProcedure: "A dissatisfied customer may return goods"
    invariant meansOfPayment: "Payment is accepted only by the methods the seller's payment policy permits"

    // excludes_role is checked when an action fills the role. The
    // capability and relation rules are specification only.
    assignment_policy for customerRole {
        requires_capability: "authenticated object"
    }
    assignment_policy for managerRole {
        requires_relation: "employed by e.com"
    }
    assignment_policy for auditorRole {
        excludes_role customerRole
    }

    ESystem fills catalogueServerRole
    ESystem fills orderTakerRole
    BuyerFirm fills customerRole
    ManagerPat fills customerRole
    BuyerFirm fills accountHolderRole
    BuyerSystem fills orderingAgentRole
    ManagerPat fills managerRole
    AuditorLee fills auditorRole
    DatabaseAdminProgram fills databaseAdministratorRole
    SalaryAdministrator fills salaryAdministratorRole

    role catalogueServerRole description: "Shows what is for sale" {
        action presentCatalogue {
            actor: catalogueServerRole
            artefact: Widget
        }
    }

    role orderTakerRole description: "Accepts, ends and cancels orders for the seller" {
        // Creates the same-day duty. The two conditions are reported.
        action acceptOrderBeforeCutoff {
            actor: orderTakerRole
            artefact: OrderRecord
            precondition: "the order was accepted before 4 PM"
            precondition: "all ordered widgets are in stock"
            effect create sameDayShipmentBurden to shippingCommunity.shippingRole
        }
        action endOrderProcessing {
            actor: orderTakerRole
            precondition: "not all items are available"
        }
        action chargeRestockingFee {
            description: "A declaration that creates the customer's debt"
            actor: orderTakerRole
            requires_permit feePermit
            precondition: "cancelled within 24 hours of the scheduled shipping"
            effect create restockingFeeBurden to accountHolderRole
        }
        // The same debt with one more condition. The caller performs it:
        // nothing in the engine acts by itself.
        action chargeRestockingFeeAutomatically {
            actor: orderTakerRole
            requires_permit feePermit
            precondition: "cancelled within 24 hours of the scheduled shipping"
            precondition: "the customer has receivables more than 60 days late"
            effect create restockingFeeBurden to accountHolderRole
        }
        action cancelContract {
            actor: orderTakerRole
            requires_permit cancelContractPermit
        }
    }

    // Two objects fill this role: the firm, and a manager of the seller.
    role customerRole description: "Anyone buying widgets" {
        instances: 1..*
        action browseCatalogue {
            actor: customerRole
        }
    }

    role accountHolderRole description: "The firm answerable for this order" {
        action payForOrder {
            actor: accountHolderRole
            favoured_by_burden paymentBurden
            emits: orderPaid
        }
        action payRestockingFee {
            actor: accountHolderRole
            favoured_by_burden restockingFeeBurden
        }
    }

    role orderingAgentRole description: "The firm's system, acting under the firm's authorization" {
        action placeOrder {
            description: "A speech act: it commits the firm"
            actor: orderingAgentRole
            artefact: OrderRecord
            requires_permit orderPermit
            inhibited_by_embargo orderingEmbargo
            emits: orderPlaced
        }
        // Cancelling does not end the delivery duty: only delivery does.
        action cancelOrder {
            actor: orderingAgentRole
        }
    }

    // The two declarations are how a broken permission or prohibition is
    // put on record. They stay outside the verifier.
    role managerRole description: "Reviews what went wrong and declares breaches" {
        action declareObstructedAudit {
            actor: managerRole
            requires_permit breachDeclarationPermit
            declares_violation_of examineRecordPermit
        }
        action declareSalaryDisclosure {
            actor: managerRole
            requires_permit breachDeclarationPermit
            declares_violation_of salaryRecordPermit
        }
        action reviewMissedShipment {
            actor: managerRole
            favoured_by_burden missedShipmentReviewBurden
        }
        action reviewLateDelivery {
            actor: managerRole
            favoured_by_burden lateDeliveryReviewBurden
        }
        action pursueOverduePayment {
            actor: managerRole
            favoured_by_burden overduePaymentBurden
        }
    }

    role auditorRole description: "Examines records and opens investigations" {
        action examineRecord {
            actor: auditorRole
            requires_permit examineRecordPermit
        }
        action openInvestigation {
            actor: auditorRole
            effect activate supplierAssignmentEmbargo
        }
    }

    role databaseAdministratorRole description: "Tests the database" {
        action displayTestRecord {
            actor: databaseAdministratorRole
            requires_permit testDisplayPermit
            precondition: "the display is part of a test"
        }
    }

    role salaryAdministratorRole description: "Works with salary records" {
        action displaySalaryRecord {
            actor: salaryAdministratorRole
            artefact: SalaryRecord
            requires_permit salaryRecordPermit
        }
    }

    applies restockingFee to action chargeRestockingFee
    applies cancellationWindow to action chargeRestockingFee
    applies automaticFeeThreshold to action chargeRestockingFeeAutomatically
    applies creditPolicy to action placeOrder
    normative_policy: customerAgreementTerms

    interaction with shippingCommunity {
        description: "Accepted orders pass to shipping"
    }
}


// ================================================================
// THE SELLER'S OTHER COMMUNITIES
// ================================================================

community systemCommunity
    description: "The e-system and its subsystems"
{
    objective: "The electronic system serves the seller"

    // Raised from outside: no action in this file emits it.
    event priceReviewDue

    ESystem fills systemRole
    AdministrationSubsystem fills administrationRole
    MarketAnalysisSubsystem fills marketAnalysisRole
    SecuritySubsystem fills securityRole

    role systemRole {
        action routeRequest {
            actor: systemRole
        }
    }
    role administrationRole {
        action recordTransaction {
            actor: administrationRole
        }
    }
    role marketAnalysisRole {
        action analyseMarket {
            actor: marketAnalysisRole
        }
    }
    role securityRole {
        action quarantineSupplierSystem {
            actor: securityRole
            effect activate zombieContactEmbargo
        }
    }
}

community supplyCommunity
    description: "The seller, its supplier and the supplier's system"
{
    objective: "Widgets are supplied on agreed terms"

    assignment_policy for widgetSupplierRole {
        requires_relation: "has a supply agreement with e.com"
    }
    assignment_policy for supplierSystemRole {
        requires_capability: "authenticated supplier system"
    }

    // Nobody fills widgetSupplierRole here: assignWidgetSupplier does.
    SupplierSystemA fills supplierSystemRole

    role widgetSupplierRole {
        action offerBid {
            actor: widgetSupplierRole
        }
    }
    interface role supplierSystemRole {
        action confirmSupplierOrder {
            actor: supplierSystemRole
        }
    }

    // The e-system is subject to this community's policy although it
    // belongs to another community.
    applies supplyTerms to object ESystem
}

community purchasingCommunity
    description: "Deciding on and sending supplier orders"
{
    objective: "Stock is replenished in time"

    event justInTimePurchaseAgreed

    PurchasingAgent fills purchasingAgentRole
    PurchasingSubsystem fills orderPlacerRole

    role purchasingAgentRole {
        // The verifier does not model a role filled by an action
        // ([W-fill-not-modelled]).
        action assignWidgetSupplier {
            actor: purchasingAgentRole
            inhibited_by_embargo supplierAssignmentEmbargo
            effect fill supplyCommunity.widgetSupplierRole with WidgetSupplier
        }
        action agreeJustInTimePurchase {
            actor: purchasingAgentRole
            emits: justInTimePurchaseAgreed
        }
    }

    role orderPlacerRole {
        action sendSupplierOrder {
            actor: orderPlacerRole
            artefact: SupplierOrder
            favoured_by_burden replenishBurden
        }
        action contactSupplierSystemA {
            actor: orderPlacerRole
            requires_permit outsideContactPermit
            inhibited_by_embargo zombieContactEmbargo
        }
        action adjustOutstandingOrders {
            actor: orderPlacerRole
            favoured_by_burden adjustOrdersBurden
        }
    }

    process reorderProcess
        description: "The same steps for any supplier system filling the supplier role"
    {
        initiates: "stock falls to the reorder point"
        terminates: "the supplier confirms the order"
        step decideReplenishment { actor: inventoryKeeperRole }
        step sendOrder { actor: orderPlacerRole artefact: SupplierOrder }
        step confirmOrder { actor: supplierSystemRole }
    }
}

// Receiving goods starts two chains that may run in either order, and
// ends when both are done. The language has no fork or join. As
// behaviour, receiveGoods creates one duty per chain, and the objective
// lists both. The conditions of completeReceiving are reported facts: the
// engine does not derive them from the two duties.
community warehouseCommunity
    description: "Receiving and keeping stock"
{
    objective: "Received widgets are recorded in both places"
        satisfaction: all_discharged(adjustInventoryBurden, adjustOrdersBurden)

    InventorySubsystem fills inventoryKeeperRole
    AdministrationSubsystem fills receiverRole

    role inventoryKeeperRole {
        action reportReorderPoint {
            actor: inventoryKeeperRole
            effect create replenishBurden to purchasingCommunity.orderPlacerRole
        }
        action adjustInventory {
            actor: inventoryKeeperRole
            favoured_by_burden adjustInventoryBurden
        }
    }

    role receiverRole {
        action receiveGoods {
            actor: receiverRole
            artefact: Widget
            effect create adjustInventoryBurden to inventoryKeeperRole
            effect create adjustOrdersBurden to purchasingCommunity.orderPlacerRole
        }
        action completeReceiving {
            actor: receiverRole
            precondition: "the inventory is adjusted"
            precondition: "the outstanding orders are adjusted"
        }
    }

    process receivingProcess {
        initiates: "a shipment arrives"
        terminates: "both records are adjusted and the receipt is closed"
        step acceptShipment { actor: receiverRole artefact: Widget }
        step recordReceipt {
            description: "Two chains that may run in either order; both must end before the next step"
            actor: receiverRole
            step inventoryChain { actor: inventoryKeeperRole }
            step ordersChain { actor: orderPlacerRole }
        }
        step closeReceipt { actor: receiverRole }
    }
}

community shippingCommunity
    description: "Scheduling and delivering orders"
{
    objective: "Accepted orders are shipped"

    ShippingSubsystem fills shippingRole
    FulfilmentExecutive fills shippingManagerRole

    role shippingRole {
        action scheduleShipment {
            actor: shippingRole
            favoured_by_burden sameDayShipmentBurden
        }
        action deliverWidgets {
            actor: shippingRole
            artefact: Widget
            favoured_by_burden deliveryBurden
            emits: widgetsDelivered
        }
    }
    role shippingManagerRole {
        // The act is permitted and recorded; the policy keeps its value.
        action setBackOrderPolicy {
            actor: shippingManagerRole
            requires_permit backOrderPolicyPermit
        }
    }

    applies backOrderPolicy to role shippingManagerRole
}

community accountingCommunity
    description: "Assets and receivables"
{
    objective: "Assets and debts are recorded"

    // The inventory subsystem fills a role here as well as in the
    // warehouse: keeping stock also reports the firm's assets.
    InventorySubsystem fills assetReporterRole

    role assetReporterRole {
        action reportAssets {
            actor: assetReporterRole
        }
    }
}

community inventoryMaintenanceCommunity
    description: "Keeps stock levels in step with the supplier system"
{
    objective: "Stock levels match demand"

    InventorySubsystem fills inventoryMaintainerRole

    interface role inventoryMaintainerRole {
        action exchangeStockForecast {
            actor: inventoryMaintainerRole
        }
    }

    interaction with supplyCommunity {
        description: "Forecasts and confirmations"
    }
}

community ratingServiceCommunity
    description: "Publishes supplier and seller rankings"
{
    objective: "Rankings are current"

    RatingService fills ratingRole
    RatingMonitor fills monitorRole

    role ratingRole {
        action publishRanking {
            actor: ratingRole
        }
    }
    interface role monitorRole {
        action exchangeRanking {
            actor: monitorRole
        }
    }
}

// A community for one purchase. agreeJustInTimePurchase raises the event
// that establishes it, and it ends with its objective. That life cycle is
// specification only: at run time its roles are filled from the start.
community justInTimeCommunity
    description: "Exists for one purchase"
{
    objective: "One purchase is delivered as it is needed"

    ECom fills justInTimeBuyerRole
    WidgetSupplier fills justInTimeSupplierRole

    role justInTimeBuyerRole {
        action acceptJustInTimeDelivery {
            actor: justInTimeBuyerRole
        }
    }
    role justInTimeSupplierRole {
        action deliverJustInTime {
            actor: justInTimeSupplierRole
        }
    }

    lifecycle {
        establishing {
            established_by: justInTimePurchaseAgreed
        }
        terminating {
            on_objective_achieved: true
        }
    }
}


// ================================================================
// DOMAINS
// The control a domain states over its objects is specification only, and
// the engine does not see an action declared in a domain's role. The
// security subsystem's act is therefore in systemCommunity.
// ================================================================

domain securityDomain characterized_by: "security control" {
    controlling_object: SecuritySubsystem
    controlled_object: ESystem
    controlled_object: PurchasingSubsystem
    controlled_object: ShippingSubsystem
    controlled_object: AdministrationSubsystem
}

domain fulfilmentPolicyDomain characterized_by: "policy control of purchasing and shipping" {
    controlling_object: FulfilmentExecutive
    controlled_object: PurchasingSubsystem
    controlled_object: ShippingSubsystem
    applies backOrderPolicy to object ShippingSubsystem
}

domain securityPolicyDomain characterized_by: "policy control of security" {
    controlling_object: CIO
    controlled_object: SecuritySubsystem
    applies defaultRecordProhibition to object SecuritySubsystem
}


// ================================================================
// PRINCIPAL AND AGENT: A SYSTEM ORDERS, A FIRM ANSWERS
//
// This is the part to read for the accountability of an automated agent.
// It answers five questions:
//
//   Who acts?                      BuyerSystem, an agent, filling
//                                  orderingAgentRole.
//   Under what authority?          orderingAuthority, granted by
//                                  BuyerFirm and revocable.
//   Who answers for the act?       BuyerFirm, through
//                                  paymentCommitment: the agent places
//                                  the order and the firm owes the money.
//   What is the record?            The ledger entry for placeOrder, which
//                                  names the agent.
//   What if the authority is       The permit no longer holds,
//   withdrawn?                     orderingEmbargo comes into force, and
//                                  the next order is refused and recorded.
// ================================================================

authorization orderingAuthority {
    authority: BuyerFirm
    to_agent: BuyerSystem
    grants_permit: orderPermit
    conditions: "Orders within the firm's purchasing limits"
    revocable: true
    on_revocation: activate orderingEmbargo
}

commitment paymentCommitment {
    by: BuyerFirm
    obligation: "Pay for the order on timely delivery"
    creates_burden: paymentBurden
    description: "Made by the firm's system in placing the order; the firm is committed"
}


// ================================================================
// DELIVERY AND PRICING: COMMITMENTS AND DELEGATION CHAINS
// e.com answers for delivery; the order taker passes the duty on to
// shipping. The chain is stated here and not performed at run time.
// ================================================================

commitment deliveryCommitment {
    by: ECom
    obligation: "Deliver the ordered widgets"
    creates_burden: deliveryBurden
}

delegation deliveryToOrderTaker {
    from: ECom
    to: ESystem
    obligation: "Deliver the ordered widgets"
    transfers_burden: deliveryBurden
    sub_delegation_allowed: true
}

delegation deliveryToShipping {
    from: ESystem
    to: ShippingSubsystem
    obligation: "Deliver the ordered widgets"
    transfers_burden: deliveryBurden
}

commitment pricingCommitment {
    by: ECom
    obligation: "Analyse the market for the price selector"
    creates_burden: marketAnalysisBurden
}

delegation pricingToPriceSelector {
    from: ECom
    to: PriceSelector
    obligation: "Analyse the market for the price selector"
    transfers_burden: marketAnalysisBurden
    sub_delegation_allowed: true
}

delegation marketAnalysis {
    from: PriceSelector
    to: MarketAnalysisSubsystem
    obligation: "Analyse the market for the price selector"
    transfers_burden: marketAnalysisBurden
}


// ================================================================
// OTHER AUTHORIZATIONS
// ================================================================

authorization auditAuthority {
    authority: ECom
    to_agent: AuditorLee
    grants_permit: examineRecordPermit
}

// Three parties may see a salary record: one permit, granted three times.
authorization salaryAccessAdministrator {
    authority: ECom
    to_agent: SalaryAdministrator
    grants_permit: salaryRecordPermit
}

authorization salaryAccessAuditor {
    authority: ECom
    to_agent: AuditorLee
    grants_permit: salaryRecordPermit
}

authorization salaryAccessManager {
    authority: ECom
    to_agent: ManagerPat
    grants_permit: salaryRecordPermit
}

authorization testDisplayAuthority {
    authority: ECom
    to_agent: DatabaseAdminProgram
    grants_permit: testDisplayPermit
}

authorization outsideContactAuthority {
    authority: CIO
    to_agent: PurchasingSubsystem
    grants_permit: outsideContactPermit
}

authorization feeAuthority {
    authority: ECom
    to_agent: ESystem
    grants_permit: feePermit
}

authorization cancellationAuthority {
    authority: ECom
    to_agent: ESystem
    grants_permit: cancelContractPermit
}

authorization backOrderAuthority {
    authority: ECom
    to_agent: FulfilmentExecutive
    grants_permit: backOrderPolicyPermit
}

authorization breachDeclarationAuthority {
    authority: ECom
    to_agent: ManagerPat
    grants_permit: breachDeclarationPermit
}

authorization creditRuleAuthority {
    authority: CFO
    to_agent: CreditHistorySubsystem
    grants_permit: creditRulePermit
}


// ================================================================
// PRESCRIPTIONS, DECLARATIONS AND EVALUATION (specification only)
// ================================================================

prescription creditPolicySetting {
    by: CFO
    establishes_rule: "The credit policy for customer firms"
}

prescription creditRuleChange {
    by: CreditHistorySubsystem
    establishes_rule: "Changes to delegated credit rules"
    requires_permit: creditRulePermit
}

// chargeRestockingFee is the act that creates this debt at run time.
declaration restockingDebt {
    by: ESystem
    state_of_affairs: "The cancelling firm owes the restocking fee"
    requires_permit: feePermit
}

declaration contractCancelled {
    by: ESystem
    state_of_affairs: "The contract is cancelled"
    requires_permit: cancelContractPermit
    effective_on_interaction: true
}

evaluation supplierBidEvaluation {
    by: ESystem
    of_target: "Supplier bids"
    result: "Ranked on price, delivery terms, on-time record and inspection reports"
}


// ================================================================
// VIOLATION RESPONSES
// Three ways to break a rule are covered:
//   1. The security subsystem stops the auditor from examining a record:
//      declared with declareObstructedAudit.
//   2. The database program displays a salary record without the permit:
//      declared with declareSalaryDisclosure.
//   3. Shipping does not schedule an order the same day: found when the
//      deadlines are checked, and answered below.
// ================================================================

violation_response missedSameDayShipment {
    on_violation_of: sameDayShipmentBurden
    obligates: ECom
    response_kind: escalate
    creates_burden: missedShipmentReviewBurden
    creates_burden_for_role: managerRole
}

violation_response lateDelivery {
    on_violation_of: deliveryBurden
    obligates: ECom
    response_kind: remediate
    creates_burden: lateDeliveryReviewBurden
    creates_burden_for_role: managerRole
}

violation_response overduePayment {
    on_violation_of: paymentBurden
    obligates: ECom
    response_kind: penalise
    creates_burden: overduePaymentBurden
    creates_burden_for_role: managerRole
}
